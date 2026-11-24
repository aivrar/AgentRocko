"""Shared, offline-friendly acquisition primitives for optional app assets.

The application has several optional payloads (quality models, SoundFonts and
Python extensions).  This module gives them one persistence contract:

* a caller must supply an immutable version, exact byte count and SHA-256;
* bytes are copied through an owned ``.part`` file with a hard cap/deadline;
* disk is reserved before the first partial file is created;
* one process at a time may publish a given asset/version;
* a validated version directory is activated with an atomic pointer; and
* the previous validated version remains available for rollback.

These checks are primarily about interrupted downloads, stale files, full
disks and reproducible personal-machine installs.  They are not intended to
turn this loopback desktop application into an Internet-facing service.
"""
from __future__ import annotations

import contextlib
import copy
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import tarfile
import threading
import time
import urllib.request
import urllib.error
import urllib.parse
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from bridge_core import DATA_DIR, log
from bridge_reliability import atomic_write_json, env_int


ACQUISITION_SCHEMA = "vme.acquisition.v1"
EXTENSIONS_ROOT = DATA_DIR / "extensions"
ACQUISITION_STATE_ROOT = DATA_DIR / "state" / "acquisitions"
LOCKS_ROOT = ACQUISITION_STATE_ROOT / "locks"
RESERVATIONS_ROOT = ACQUISITION_STATE_ROOT / "reservations"

CHUNK_BYTES = env_int("VME_ACQUISITION_CHUNK_BYTES", 1024 * 1024, 64 * 1024, 8 * 1024 * 1024)
MIN_FREE_BYTES = env_int(
    "VME_ACQUISITION_MIN_FREE_MB", 512, 32, 1024 * 1024
) * 1024 * 1024
LOCK_STALE_SECONDS = env_int(
    "VME_ACQUISITION_LOCK_STALE_SECONDS", 4 * 60 * 60, 60, 7 * 24 * 60 * 60
)
LOCK_MALFORMED_GRACE_SECONDS = env_int(
    "VME_ACQUISITION_LOCK_MALFORMED_GRACE_SECONDS", 10, 1, 60
)
RESERVATION_STALE_SECONDS = env_int(
    "VME_ACQUISITION_RESERVATION_STALE_SECONDS", 24 * 60 * 60, 300, 30 * 24 * 60 * 60
)
MAX_MANIFEST_FILES = env_int("VME_ACQUISITION_MAX_MANIFEST_FILES", 20_000, 1, 200_000)
MAX_TREE_SCAN_ENTRIES = env_int(
    "VME_ACQUISITION_MAX_TREE_ENTRIES",
    MAX_MANIFEST_FILES * 2 + 1,
    MAX_MANIFEST_FILES,
    500_000,
)
MAX_STATE_MARKERS = env_int(
    "VME_ACQUISITION_MAX_STATE_MARKERS", 4_096, 64, 100_000
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$", re.I)
_COMPONENT_RE = re.compile(r"[^A-Za-z0-9._+-]+")
_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, tuple[threading.RLock, int]] = {}
_VALIDATION_CACHE_LOCK = threading.Lock()
_VALIDATION_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}


class AcquisitionError(RuntimeError):
    """A bounded acquisition or publish operation could not complete."""


class AcquisitionCancelled(AcquisitionError):
    """The caller requested cancellation before activation."""


@dataclass(frozen=True)
class FileSpec:
    """Immutable declaration for one acquired file."""

    path: str
    bytes: int
    sha256: str
    source: str

    @classmethod
    def from_mapping(cls, raw: dict[str, Any]) -> "FileSpec":
        if not isinstance(raw, dict):
            raise AcquisitionError("file metadata must be an object")
        rel = _safe_relative_path(raw.get("path"))
        try:
            expected = int(raw.get("bytes"))
        except (TypeError, ValueError) as exc:
            raise AcquisitionError(f"invalid expected byte count for {rel}") from exc
        if expected <= 0:
            raise AcquisitionError(f"expected byte count must be positive for {rel}")
        digest = str(raw.get("sha256") or "").strip().lower()
        if not _SHA256_RE.fullmatch(digest):
            raise AcquisitionError(f"invalid SHA-256 for {rel}")
        source = str(raw.get("source") or raw.get("url") or "").strip()
        if not source:
            raise AcquisitionError(f"missing immutable source for {rel}")
        return cls(path=rel, bytes=expected, sha256=digest, source=source)

    def public(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "source": self.source,
        }


def _safe_component(value: Any, label: str = "component") -> str:
    raw = str(value or "").strip()
    text = _COMPONENT_RE.sub("-", raw).strip(".-")
    reserved = {
        "con", "prn", "aux", "nul",
        *(f"com{index}" for index in range(1, 10)),
        *(f"lpt{index}" for index in range(1, 10)),
    }
    if (
        not text
        or text != raw
        or text in {".", ".."}
        or len(text) > 160
        or text.rstrip(" .") != text
        or text.split(".", 1)[0].casefold() in reserved
    ):
        raise AcquisitionError(f"invalid {label}")
    return text


def _safe_relative_path(value: Any) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    path = Path(raw)
    parts = raw.split("/")
    if (
        not raw
        or path.is_absolute()
        or bool(path.drive)
        or any(part in {"", ".", ".."} for part in parts)
        or any(":" in part or part.rstrip(" .") != part for part in parts)
    ):
        raise AcquisitionError("asset file path must be a safe relative path")
    return path.as_posix()


def _is_linklike(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        attrs = int(getattr(path.lstat(), "st_file_attributes", 0) or 0)
        return bool(attrs & int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)))
    except OSError:
        return False


def _inside(path: Path, root: Path) -> Path:
    lexical = Path(os.path.abspath(os.fspath(path)))
    lexical_root = Path(os.path.abspath(os.fspath(root)))
    try:
        lexical.relative_to(lexical_root)
    except (OSError, ValueError) as exc:
        raise AcquisitionError(f"path escapes acquisition root: {path}") from exc
    cursor = lexical
    while cursor != lexical_root:
        if _is_linklike(cursor):
            raise AcquisitionError(f"path traverses a link or junction: {cursor}")
        cursor = cursor.parent
    resolved = lexical.resolve()
    try:
        resolved.relative_to(lexical_root.resolve())
    except (OSError, ValueError) as exc:
        raise AcquisitionError(f"path escapes acquisition root: {path}") from exc
    return resolved


def _nearest_existing(path: Path) -> Path:
    current = path.resolve()
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def _fsync_directory(path: Path) -> None:
    """Best-effort directory durability after an atomic publish."""
    try:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        fd = os.open(str(path), flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def sha256_file(path: Path, *, cancel_event: threading.Event | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise AcquisitionCancelled("acquisition cancelled during verification")
            block = handle.read(CHUNK_BYTES)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


@contextlib.contextmanager
def _local_asset_lock(
    key: str,
    deadline: float,
    cancel_event: threading.Event | None,
) -> Iterator[None]:
    """Bounded same-process serialization without splitting a waiter queue."""

    with _THREAD_LOCKS_GUARD:
        entry = _THREAD_LOCKS.get(key)
        if entry is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = (lock, 1)
        else:
            lock, users = entry
            _THREAD_LOCKS[key] = (lock, users + 1)
    acquired = False
    try:
        while not acquired:
            if cancel_event is not None and cancel_event.is_set():
                raise AcquisitionCancelled("acquisition cancelled while waiting for local install lock")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out waiting for local acquisition lock")
            acquired = lock.acquire(timeout=min(0.1, remaining))
        yield
    finally:
        if acquired:
            lock.release()
        # Every holder and waiter registers before it can block. Keep the same
        # lock object until the last registered caller exits; probing an RLock
        # cannot reveal queued waiters and previously split one key into
        # competing queues under contention.
        with _THREAD_LOCKS_GUARD:
            current = _THREAD_LOCKS.get(key)
            if current is not None and current[0] is lock:
                remaining = current[1] - 1
                if remaining <= 0:
                    _THREAD_LOCKS.pop(key, None)
                else:
                    _THREAD_LOCKS[key] = (lock, remaining)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _local_lock_key(path: Path) -> str:
    """Return one stable spelling before or after a Windows path exists."""

    value = os.path.normcase(os.path.abspath(os.fspath(path)))
    if os.name == "nt":
        if value.startswith("\\\\?\\unc\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
    return value


def _bounded_marker_files(root: Path, suffix: str) -> list[Path]:
    rows: list[Path] = []
    root.mkdir(parents=True, exist_ok=True)
    try:
        with os.scandir(root) as entries:
            for count, entry in enumerate(entries, start=1):
                if count > MAX_STATE_MARKERS:
                    raise AcquisitionError(
                        f"acquisition state marker bound exceeded under {root}"
                    )
                try:
                    is_junction = getattr(entry, "is_junction", None)
                    if entry.is_symlink() or bool(
                        callable(is_junction) and is_junction()
                    ):
                        continue
                    if (
                        entry.is_file(follow_symlinks=False)
                        and entry.name.casefold().endswith(suffix.casefold())
                    ):
                        rows.append(Path(entry.path))
                except OSError as exc:
                    raise AcquisitionError(
                        f"cannot inspect acquisition state marker {entry.path}: {exc}"
                    ) from exc
    except OSError as exc:
        raise AcquisitionError(
            f"cannot scan acquisition state markers under {root}: {exc}"
        ) from exc
    return rows


def _bounded_tree_entries(
    root: Path, *, max_entries: int = MAX_TREE_SCAN_ENTRIES,
    recursive: bool = True,
) -> tuple[list[tuple[Path, bool]], bool, list[str]]:
    """Return a non-link-following, entry-bounded tree snapshot."""

    rows: list[tuple[Path, bool]] = []
    errors: list[str] = []
    truncated = False
    if not root.is_dir():
        return rows, truncated, errors
    stack = [root]
    visited = 0
    while stack:
        directory = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if visited >= max_entries:
                        truncated = True
                        return rows, truncated, errors
                    visited += 1
                    try:
                        is_junction = getattr(entry, "is_junction", None)
                        if entry.is_symlink() or bool(
                            callable(is_junction) and is_junction()
                        ):
                            errors.append(f"link or junction is not allowed: {entry.path}")
                            continue
                        path = Path(entry.path)
                        if _is_linklike(path):
                            errors.append(f"link or junction is not allowed: {entry.path}")
                            continue
                        is_dir = entry.is_dir(follow_symlinks=False)
                        rows.append((path, is_dir))
                        if is_dir and recursive:
                            stack.append(path)
                    except OSError as exc:
                        if len(errors) < 20:
                            errors.append(f"{entry.path}: {exc}")
        except OSError as exc:
            if len(errors) < 20:
                errors.append(f"{directory}: {exc}")
    return rows, truncated, errors[:20]


def _pid_alive(pid_value: Any) -> bool:
    try:
        pid = int(pid_value)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            process_query = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(process_query, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return int(code.value) == 259  # STILL_ACTIVE
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except (AttributeError, OSError):
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (ProcessLookupError, OSError):
        return False


@contextlib.contextmanager
def asset_lock(
    asset_id: str,
    version: str,
    *,
    timeout_seconds: float,
    cancel_event: threading.Event | None = None,
) -> Iterator[dict[str, Any]]:
    """Acquire an in-process and cross-process single-flight lock."""

    safe_id = _safe_component(asset_id, "asset id")
    safe_version = _safe_component(version, "asset version")
    key = f"{safe_id}--{safe_version}"
    token = uuid.uuid4().hex
    lock_path = LOCKS_ROOT / f"{key}.lock"
    deadline = time.monotonic() + max(0.1, float(timeout_seconds))
    with _local_asset_lock(_local_lock_key(lock_path), deadline, cancel_event):
        LOCKS_ROOT.mkdir(parents=True, exist_ok=True)
        fd: int | None = None
        while fd is None:
            if cancel_event is not None and cancel_event.is_set():
                raise AcquisitionCancelled("acquisition cancelled while waiting for install lock")
            try:
                candidate_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    age = time.time() - lock_path.stat().st_mtime
                    owner = _read_json(lock_path)
                    owner_pid = owner.get("pid")
                    # A complete lock record whose process has exited is safe
                    # to reclaim immediately.  A just-created/partial record
                    # gets the stale grace period so its writer is never raced.
                    abandoned = bool(owner_pid) and not _pid_alive(owner_pid)
                    malformed_stale = not owner and age > LOCK_MALFORMED_GRACE_SECONDS
                    if abandoned or malformed_stale:
                        stale = lock_path.with_name(lock_path.name + f".stale-{uuid.uuid4().hex}")
                        try:
                            os.replace(lock_path, stale)
                            stale.unlink(missing_ok=True)
                            continue
                        except FileNotFoundError:
                            continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timed out waiting for acquisition lock: {safe_id}@{safe_version}")
                if cancel_event is not None:
                    cancel_event.wait(0.1)
                else:
                    time.sleep(0.1)
                continue
            try:
                payload = json.dumps({
                    "schema": ACQUISITION_SCHEMA,
                    "token": token,
                    "pid": os.getpid(),
                    "asset_id": safe_id,
                    "version": safe_version,
                    "created_at": time.time(),
                }, sort_keys=True).encode("utf-8")
                written = os.write(candidate_fd, payload)
                if written != len(payload):
                    raise OSError(f"short acquisition-lock write ({written}/{len(payload)} bytes)")
                os.fsync(candidate_fd)
                fd = candidate_fd
            except BaseException:
                try:
                    os.close(candidate_fd)
                except OSError:
                    pass
                try:
                    lock_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
        try:
            yield {
                "asset_id": safe_id,
                "version": safe_version,
                "token": token,
                "lock_path": str(lock_path),
            }
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                current = _read_json(lock_path)
                if current.get("token") == token:
                    lock_path.unlink(missing_ok=True)
            except OSError:
                pass


def _volume_key(path: Path) -> str:
    resolved = _nearest_existing(path)
    return (resolved.anchor or str(resolved)).casefold()


def _active_reservation_bytes(volume: str, now: float) -> int:
    total = 0
    RESERVATIONS_ROOT.mkdir(parents=True, exist_ok=True)
    for marker in _bounded_marker_files(RESERVATIONS_ROOT, ".json"):
        raw = _read_json(marker)
        try:
            created = float(raw.get("created_at") or 0.0)
            expires = float(raw.get("expires_at") or 0.0)
            reserved_bytes = int(raw.get("bytes") or 0)
            expired = (
                raw.get("schema") != ACQUISITION_SCHEMA
                or reserved_bytes <= 0
                or expires < now
                or now - created > RESERVATION_STALE_SECONDS
                or not _pid_alive(raw.get("pid"))
            )
        except (TypeError, ValueError):
            expired = True
            reserved_bytes = 0
        if not raw or expired:
            try:
                marker.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        if str(raw.get("volume") or "").casefold() != volume:
            continue
        total += reserved_bytes
    return total


@contextlib.contextmanager
def _reserve_disk_capacity(
    destination: Path,
    required_bytes: int,
    *,
    owner: str,
    ttl_seconds: int = RESERVATION_STALE_SECONDS,
) -> Iterator[dict[str, Any]]:
    """Reserve capacity before any partial destination is created."""

    try:
        need = int(required_bytes)
    except (TypeError, ValueError) as exc:
        raise AcquisitionError("disk reservation byte count is invalid") from exc
    if need <= 0:
        raise AcquisitionError("disk reservation byte count must be positive")
    existing = _nearest_existing(destination)
    volume = _volume_key(existing)
    reservation_id = uuid.uuid4().hex
    marker = RESERVATIONS_ROOT / f"{reservation_id}.json"
    cancel = threading.Event()
    # Serialize the free-space snapshot + marker publication across processes.
    with asset_lock("disk-reservations", hashlib.sha256(volume.encode()).hexdigest()[:20],
                    timeout_seconds=30, cancel_event=cancel):
        try:
            free = int(shutil.disk_usage(str(existing)).free)
        except OSError as exc:
            raise AcquisitionError(f"cannot determine free disk at {existing}: {exc}") from exc
        reserved = _active_reservation_bytes(volume, time.time())
        available = free - reserved - MIN_FREE_BYTES
        if need > available:
            raise AcquisitionError(
                "insufficient disk for optional asset: "
                f"need {need} bytes plus {MIN_FREE_BYTES} bytes free reserve; "
                f"available after active reservations is {max(0, available)} bytes"
            )
        now = time.time()
        atomic_write_json(marker, {
            "schema": ACQUISITION_SCHEMA,
            "id": reservation_id,
            "owner": str(owner)[:200],
            "pid": os.getpid(),
            "volume": volume,
            "destination": str(destination),
            "bytes": need,
            "created_at": now,
            "expires_at": now + max(60, int(ttl_seconds)),
        }, backup_count=0, max_bytes=32 * 1024)
    try:
        yield {
            "id": reservation_id,
            "bytes": need,
            "free_before": free,
            "reserved_before": reserved,
            "min_free_bytes": MIN_FREE_BYTES,
            "marker": str(marker),
        }
    finally:
        try:
            marker.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("could not release acquisition reservation %s: %s", marker, exc)


@contextlib.contextmanager
def reserve_disk(
    destination: Path,
    required_bytes: int,
    *,
    owner: str,
    ttl_seconds: int = RESERVATION_STALE_SECONDS,
) -> Iterator[dict[str, Any]]:
    """Reserve both volume capacity and the destination's storage quota.

    The acquisition marker remains the volume-level compatibility contract
    used by existing installers.  When the destination belongs to a unified
    storage category, an outer reservation also accounts for category/global
    quotas and for non-acquisition producers such as render and TTS.
    """

    central = None
    category = None
    try:
        import bridge_storage

        category = bridge_storage.category_for_path(destination)
        if category is not None:
            central = bridge_storage.reserve_storage(
                category,
                destination,
                required_bytes,
                owner=f"acquisition:{owner}",
            )
            central.acquire()
    except ImportError:
        # The standalone acquisition helper remains usable in minimal tools
        # that intentionally do not package the application storage module.
        central = None
        category = None
    except Exception as exc:
        if central is not None:
            central.release()
        raise AcquisitionError(f"storage reservation failed: {exc}") from exc

    try:
        with _reserve_disk_capacity(
            destination,
            required_bytes,
            owner=owner,
            ttl_seconds=ttl_seconds,
        ) as result:
            yield {
                **result,
                "storage_category": category,
                "storage_reservation_id": getattr(central, "id", None),
            }
    finally:
        if central is not None:
            central.release()


def reservation_status() -> dict[str, Any]:
    now = time.time()
    totals: dict[str, int] = {}
    count = 0
    RESERVATIONS_ROOT.mkdir(parents=True, exist_ok=True)
    for path in _bounded_marker_files(RESERVATIONS_ROOT, ".json"):
        raw = _read_json(path)
        volume = str(raw.get("volume") or "").casefold()
        try:
            created = float(raw.get("created_at") or 0.0)
            expires = float(raw.get("expires_at") or 0.0)
            expired = (
                not raw
                or raw.get("schema") != ACQUISITION_SCHEMA
                or not volume
                or expires < now
                or now - created > RESERVATION_STALE_SECONDS
                or not _pid_alive(raw.get("pid"))
            )
        except (TypeError, ValueError):
            expired = True
        if not expired:
            try:
                reserved_bytes = int(raw.get("bytes") or 0)
                if reserved_bytes <= 0:
                    raise ValueError("reservation bytes must be positive")
                totals[volume] = totals.get(volume, 0) + reserved_bytes
                count += 1
                continue
            except (TypeError, ValueError):
                expired = True
        try:
            if expired:
                path.unlink(missing_ok=True)
        except OSError:
            pass
    return {
        "root": str(RESERVATIONS_ROOT),
        "active": count,
        "reserved_bytes_by_volume": totals,
        "min_free_bytes": MIN_FREE_BYTES,
    }


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AcquisitionCancelled("optional asset acquisition cancelled")


def acquire_file(
    spec: FileSpec | dict[str, Any],
    destination: Path,
    *,
    cancel_event: threading.Event | None = None,
    timeout_seconds: float = 900,
    max_bytes: int | None = None,
    source_override: str | Path | None = None,
    progress: Callable[[int, int], None] | None = None,
    owner: str = "optional-asset",
    reserve: bool = True,
) -> dict[str, Any]:
    """Copy/download one immutable file and atomically publish it in staging."""

    item = spec if isinstance(spec, FileSpec) else FileSpec.from_mapping(spec)
    cap = int(max_bytes if max_bytes is not None else item.bytes)
    if cap < item.bytes or cap <= 0:
        raise AcquisitionError(f"output cap is smaller than expected file {item.path}")
    deadline = time.monotonic() + max(1.0, float(timeout_seconds))
    source = str(source_override if source_override is not None else item.source).strip()
    if not source:
        raise AcquisitionError(f"no source available for {item.path}")
    reservation_bytes = max(cap, item.bytes) + min(64 * 1024 * 1024, max(8 * 1024 * 1024, item.bytes // 10))
    reservation_context = (
        reserve_disk(destination, reservation_bytes, owner=owner)
        if reserve
        else contextlib.nullcontext({"external": True, "bytes": reservation_bytes})
    )
    with reservation_context as reservation:
        _check_cancel(cancel_event)
        destination.parent.mkdir(parents=True, exist_ok=True)
        part = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.part")
        received = 0
        digest = hashlib.sha256()
        response = None
        input_handle = None
        source_kind = "local"
        try:
            local_candidate = Path(source).expanduser()
            if local_candidate.is_file():
                source_path = local_candidate.resolve()
                size = source_path.stat().st_size
                if size != item.bytes:
                    raise AcquisitionError(
                        f"source size mismatch for {item.path}: got {size}, expected {item.bytes}"
                    )
                if size > cap:
                    raise AcquisitionError(f"source exceeds output cap for {item.path}")
                input_handle = source_path.open("rb")
                resolved_source = str(source_path)
            else:
                source_kind = "http"
                scheme = urllib.parse.urlsplit(source).scheme.casefold()
                if scheme not in {"http", "https"}:
                    raise FileNotFoundError(f"local optional-asset source does not exist: {source}")
                request = urllib.request.Request(
                    source,
                    headers={"User-Agent": "VideoMakerEditor/portable-acquisition-v1"},
                )
                try:
                    response = urllib.request.urlopen(
                        request,
                        timeout=min(30.0, max(1.0, timeout_seconds)),
                    )
                except (OSError, ValueError, urllib.error.URLError) as exc:
                    raise AcquisitionError(f"optional-asset source is unavailable for {item.path}: {exc}") from exc
                input_handle = response
                resolved_source = str(getattr(response, "url", source) or source)
                if urllib.parse.urlsplit(resolved_source).scheme.casefold() not in {"http", "https"}:
                    raise AcquisitionError(f"source redirected to an unsupported transport for {item.path}")
                header = response.headers.get("Content-Length")
                if header:
                    try:
                        declared = int(header)
                    except (TypeError, ValueError) as exc:
                        raise AcquisitionError(f"invalid Content-Length for {item.path}") from exc
                    if declared != item.bytes:
                        raise AcquisitionError(
                            f"server size mismatch for {item.path}: declared {declared}, expected {item.bytes}"
                        )
                    if declared > cap:
                        raise AcquisitionError(f"server response exceeds output cap for {item.path}")
            with part.open("xb") as output:
                while True:
                    _check_cancel(cancel_event)
                    if time.monotonic() > deadline:
                        raise TimeoutError(f"acquisition deadline exceeded for {item.path}")
                    block = input_handle.read(min(CHUNK_BYTES, cap - received + 1))
                    if not block:
                        break
                    received += len(block)
                    if received > cap:
                        raise AcquisitionError(f"received data exceeds output cap for {item.path}")
                    output.write(block)
                    digest.update(block)
                    if progress:
                        progress(received, item.bytes)
                output.flush()
                os.fsync(output.fileno())
            if received != item.bytes:
                raise AcquisitionError(
                    f"download incomplete for {item.path}: got {received}, expected {item.bytes}"
                )
            actual = digest.hexdigest()
            if actual != item.sha256:
                raise AcquisitionError(
                    f"SHA-256 mismatch for {item.path}: got {actual}, expected {item.sha256}"
                )
            os.replace(part, destination)
            _fsync_directory(destination.parent)
            return {
                "path": str(destination),
                "bytes": received,
                "sha256": actual,
                "source": resolved_source,
                "source_kind": source_kind,
                "reservation": reservation,
            }
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            elif input_handle is not None:
                try:
                    input_handle.close()
                except Exception:
                    pass
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass


def extract_archive(
    archive: Path,
    destination: Path,
    *,
    max_files: int,
    max_extracted_bytes: int,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Extract a ZIP/TAR payload with bounded member count and expanded size."""

    file_cap = max(1, min(MAX_MANIFEST_FILES, int(max_files)))
    byte_cap = max(1, int(max_extracted_bytes))
    suffix = archive.name.lower()
    members: list[tuple[str, int, Any]] = []
    mode = ""
    handle: Any = None
    try:
        if suffix.endswith(".zip"):
            handle = zipfile.ZipFile(archive, "r")
            mode = "zip"
            for info in handle.infolist():
                if info.is_dir():
                    continue
                members.append((_safe_relative_path(info.filename), int(info.file_size), info))
        elif suffix.endswith((".tar", ".tar.gz", ".tgz", ".tar.xz")):
            handle = tarfile.open(archive, "r:*")
            mode = "tar"
            for info in handle.getmembers():
                if info.isdir():
                    continue
                if not info.isfile():
                    handle.close()
                    raise AcquisitionError(f"unsupported archive member type: {info.name}")
                members.append((_safe_relative_path(info.name), int(info.size), info))
        else:
            raise AcquisitionError(f"unsupported archive type: {archive.name}")
    except (AcquisitionError, zipfile.BadZipFile, tarfile.TarError, OSError, ValueError) as exc:
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        if isinstance(exc, AcquisitionError):
            raise
        raise AcquisitionError(f"archive is unreadable or corrupt: {archive.name}: {exc}") from exc
    if any(size < 0 for _name, size, _info in members):
        handle.close()
        raise AcquisitionError("archive contains an invalid negative member size")
    total = sum(size for _name, size, _info in members)
    if len(members) > file_cap:
        handle.close()
        raise AcquisitionError(f"archive has {len(members)} files; cap is {file_cap}")
    if total > byte_cap:
        handle.close()
        raise AcquisitionError(f"archive expands to {total} bytes; cap is {byte_cap}")
    if destination.exists():
        handle.close()
        raise AcquisitionError(f"archive destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    extracting = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.extracting")
    extracting.mkdir(parents=False, exist_ok=False)
    written = 0
    try:
        for rel, declared, info in members:
            _check_cancel(cancel_event)
            target = _inside(extracting / Path(rel), extracting)
            target.parent.mkdir(parents=True, exist_ok=True)
            source_handle = handle.open(info, "r") if mode == "zip" else handle.extractfile(info)
            if source_handle is None:
                raise AcquisitionError(f"cannot read archive member: {rel}")
            actual = 0
            with source_handle, target.open("xb") as output:
                while True:
                    _check_cancel(cancel_event)
                    block = source_handle.read(CHUNK_BYTES)
                    if not block:
                        break
                    actual += len(block)
                    written += len(block)
                    if actual > declared or written > byte_cap:
                        raise AcquisitionError(f"archive output cap exceeded while extracting {rel}")
                    output.write(block)
                output.flush()
                os.fsync(output.fileno())
            if actual != declared:
                raise AcquisitionError(f"archive member is truncated: {rel}")
        os.replace(extracting, destination)
        _fsync_directory(destination.parent)
    except (zipfile.BadZipFile, tarfile.TarError, OSError, RuntimeError) as exc:
        if isinstance(exc, (AcquisitionError, AcquisitionCancelled)):
            raise
        raise AcquisitionError(f"archive extraction failed: {archive.name}: {exc}") from exc
    finally:
        handle.close()
        shutil.rmtree(extracting, ignore_errors=True)
    return {"files": len(members), "bytes": written, "destination": str(destination)}


def build_tree_manifest(
    root: Path,
    *,
    asset_id: str,
    version: str,
    source: str,
    license_name: str,
    compatibility: list[str] | tuple[str, ...],
    declared_files: list[FileSpec] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    rows: list[dict[str, Any]] = []
    declared = {item.path: item for item in (declared_files or [])}
    entries, truncated, scan_errors = _bounded_tree_entries(
        root, max_entries=MAX_TREE_SCAN_ENTRIES
    )
    if truncated:
        raise AcquisitionError("asset tree exceeds manifest entry cap")
    if scan_errors:
        raise AcquisitionError("asset tree cannot be safely inventoried: " + scan_errors[0])
    files = sorted(
        (path for path, is_dir in entries if not is_dir and path.is_file()),
        key=lambda item: item.relative_to(root).as_posix(),
    )
    for path in files:
        rel = path.relative_to(root).as_posix()
        if rel == "manifest.json" or rel.lower().endswith(".part"):
            continue
        stat = path.stat()
        row = {
            "path": rel,
            "bytes": int(stat.st_size),
            "sha256": sha256_file(path, cancel_event=cancel_event),
        }
        expected = declared.get(rel)
        if expected:
            row["source"] = expected.source
        rows.append(row)
        if len(rows) > MAX_MANIFEST_FILES:
            raise AcquisitionError("asset tree exceeds manifest file cap")
    if not rows:
        raise AcquisitionError("optional asset version contains no payload files")
    if declared:
        by_path = {row["path"]: row for row in rows}
        if set(by_path) != set(declared):
            missing = sorted(set(declared) - set(by_path))
            extra = sorted(set(by_path) - set(declared))
            raise AcquisitionError(f"asset file set mismatch; missing={missing[:8]} extra={extra[:8]}")
        for rel, expected in declared.items():
            row = by_path[rel]
            if row["bytes"] != expected.bytes or row["sha256"] != expected.sha256:
                raise AcquisitionError(f"asset file verification mismatch: {rel}")
    return {
        "schema": ACQUISITION_SCHEMA,
        "asset_id": _safe_component(asset_id, "asset id"),
        "version": _safe_component(version, "asset version"),
        "source": str(source)[:2000],
        "license": str(license_name)[:500],
        "compatibility": [str(item)[:200] for item in compatibility][:64],
        "acquired_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "payload_files": len(rows),
        "payload_bytes": sum(int(row["bytes"]) for row in rows),
        "files": rows,
    }


def _tree_stat_fingerprint(root: Path) -> tuple[Any, ...]:
    rows: list[tuple[str, int, int]] = []
    entries, truncated, scan_errors = _bounded_tree_entries(
        root, max_entries=MAX_TREE_SCAN_ENTRIES
    )
    if truncated:
        return ("stat-error", "entry-bound", MAX_TREE_SCAN_ENTRIES)
    if scan_errors:
        return ("stat-error", "scan", *scan_errors)
    try:
        for path, is_dir in entries:
            if is_dir or not path.is_file():
                continue
            stat = path.stat()
            rows.append((path.relative_to(root).as_posix(), int(stat.st_size), int(stat.st_mtime_ns)))
    except OSError as exc:
        return ("stat-error", type(exc).__name__, str(exc))
    rows.sort()
    return tuple(rows)


def validate_tree(root: Path, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    marker = root / "manifest.json"
    raw = manifest if isinstance(manifest, dict) else _read_json(marker)
    cache_key = str(root.resolve()).casefold()
    fingerprint: tuple[Any, ...] | None = None
    if manifest is None:
        fingerprint = _tree_stat_fingerprint(root)
        with _VALIDATION_CACHE_LOCK:
            cached = _VALIDATION_CACHE.get(cache_key)
            if cached and cached[0] == fingerprint:
                return copy.deepcopy(cached[1])
    errors: list[str] = []
    if raw.get("schema") != ACQUISITION_SCHEMA:
        errors.append("acquisition manifest schema is missing or unsupported")
    try:
        _safe_component(raw.get("asset_id"), "asset id")
        _safe_component(raw.get("version"), "asset version")
    except AcquisitionError as exc:
        errors.append(str(exc))
    if not str(raw.get("source") or "").strip():
        errors.append("acquisition manifest source is missing")
    if not str(raw.get("license") or "").strip():
        errors.append("acquisition manifest license is missing")
    if not isinstance(raw.get("compatibility"), list):
        errors.append("acquisition manifest compatibility must be a list")
    files = raw.get("files") if isinstance(raw.get("files"), list) else []
    if not files:
        errors.append("acquisition manifest has no files")
    elif len(files) > MAX_MANIFEST_FILES:
        errors.append("acquisition manifest exceeds file cap")
    declared: set[str] = set()
    bytes_total = 0
    for item in files[:MAX_MANIFEST_FILES]:
        try:
            if not isinstance(item, dict):
                raise AcquisitionError("acquisition manifest file row must be an object")
            rel = _safe_relative_path(item.get("path"))
            try:
                expected_bytes = int(item.get("bytes"))
            except (TypeError, ValueError) as exc:
                raise AcquisitionError(f"invalid expected byte count for {rel}") from exc
            if expected_bytes < 0:
                raise AcquisitionError(f"expected byte count cannot be negative for {rel}")
            expected_sha = str(item.get("sha256") or "").strip().lower()
            if not _SHA256_RE.fullmatch(expected_sha):
                raise AcquisitionError(f"invalid SHA-256 for {rel}")
            if rel in declared:
                raise AcquisitionError(f"duplicate acquisition manifest path: {rel}")
            path = _inside(root / Path(rel), root)
            declared.add(rel)
            if not path.is_file():
                errors.append(f"missing file: {rel}")
                continue
            size = path.stat().st_size
            bytes_total += size
            if size != expected_bytes:
                errors.append(f"size mismatch: {rel}")
                continue
            if sha256_file(path) != expected_sha:
                errors.append(f"SHA-256 mismatch: {rel}")
        except (AcquisitionError, OSError) as exc:
            errors.append(str(exc))
    actual: set[str] = set()
    entries, truncated, scan_errors = _bounded_tree_entries(
        root, max_entries=MAX_TREE_SCAN_ENTRIES
    )
    if truncated:
        errors.append("asset tree exceeds validation entry cap")
    errors.extend(f"asset tree scan failed: {item}" for item in scan_errors)
    if not truncated and not scan_errors:
        for path, is_dir in entries:
            if is_dir or not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if rel == "manifest.json" or path.name.lower().endswith(".part"):
                continue
            actual.add(rel)
    extra = sorted(actual - declared)
    if extra:
        errors.append("untracked file(s): " + ", ".join(extra[:8]))
    try:
        if int(raw.get("payload_files")) != len(declared):
            errors.append("acquisition manifest payload file count mismatch")
    except (TypeError, ValueError):
        errors.append("acquisition manifest payload file count is invalid")
    try:
        if int(raw.get("payload_bytes")) != bytes_total:
            errors.append("acquisition manifest payload byte count mismatch")
    except (TypeError, ValueError):
        errors.append("acquisition manifest payload byte count is invalid")
    result = {
        "ok": not errors,
        "status": "verified" if not errors else "mismatch",
        "errors": errors[:40],
        "manifest": raw,
        "payload_files": len(actual),
        "payload_bytes": bytes_total,
        "path": str(root),
    }
    if fingerprint is not None:
        with _VALIDATION_CACHE_LOCK:
            if len(_VALIDATION_CACHE) >= 128 and cache_key not in _VALIDATION_CACHE:
                _VALIDATION_CACHE.pop(next(iter(_VALIDATION_CACHE)))
            _VALIDATION_CACHE[cache_key] = (fingerprint, copy.deepcopy(result))
    return result


def read_active(asset_root: Path) -> dict[str, Any]:
    pointer = _read_json(asset_root / "active.json")
    if pointer and pointer.get("schema") != ACQUISITION_SCHEMA:
        return {
            "ok": False,
            "status": "invalid_pointer",
            "pointer": pointer,
            "path": "",
            "errors": ["active pointer schema is missing or unsupported"],
        }
    relative = str(pointer.get("relative_path") or "")
    if not relative:
        return {"ok": False, "status": "missing", "pointer": pointer, "path": ""}
    try:
        path = _inside(asset_root / Path(_safe_relative_path(relative)), asset_root)
    except AcquisitionError as exc:
        return {"ok": False, "status": "invalid_pointer", "pointer": pointer, "path": "", "errors": [str(exc)]}
    if path.parent.name != "versions":
        return {
            "ok": False,
            "status": "invalid_pointer",
            "pointer": pointer,
            "path": str(path),
            "errors": ["active pointer must select a direct child of versions"],
        }
    validation = validate_tree(path)
    manifest = validation.get("manifest") or {}
    if validation.get("ok") and (
        str(pointer.get("asset_id") or "") != str(manifest.get("asset_id") or "")
        or str(pointer.get("version") or "") != str(manifest.get("version") or "")
        or str(manifest.get("version") or "") != path.name
    ):
        validation = {
            **validation,
            "ok": False,
            "status": "mismatch",
            "errors": ["active pointer identity does not match the published version manifest"],
        }
    return {**validation, "pointer": pointer, "path": str(path)}


def _activate(asset_root: Path, version_dir: Path, manifest: dict[str, Any], *,
              fault_hook: Callable[[str, Path], None] | None = None) -> dict[str, Any]:
    current = _read_json(asset_root / "active.json")
    relative = version_dir.resolve().relative_to(asset_root.resolve()).as_posix()
    previous = str(current.get("relative_path") or "")
    payload = {
        "schema": ACQUISITION_SCHEMA,
        "asset_id": manifest.get("asset_id"),
        "version": manifest.get("version"),
        "relative_path": relative,
        "previous_relative_path": previous if previous and previous != relative else str(current.get("previous_relative_path") or ""),
        "activated_at": time.time(),
    }
    atomic_write_json(
        asset_root / "active.json",
        payload,
        backup_count=1,
        max_bytes=64 * 1024,
        fault_hook=fault_hook,
    )
    return payload


@contextlib.contextmanager
def _publication_lock(asset_root: Path) -> Iterator[None]:
    """Serialize pointer/retention changes for an asset across processes."""
    identity = hashlib.sha256(str(asset_root.resolve()).casefold().encode("utf-8")).hexdigest()[:24]
    with asset_lock(
        f"asset-publication-{identity}",
        "active",
        timeout_seconds=120,
    ):
        yield


def _publish_version_locked(
    asset_root: Path,
    staging: Path,
    manifest: dict[str, Any],
    *,
    retain_versions: int = 2,
    fault_hook: Callable[[str, Path], None] | None = None,
) -> dict[str, Any]:
    asset_root = asset_root.resolve()
    staging = _inside(staging, asset_root)
    _safe_component(manifest.get("asset_id"), "asset id")
    version = _safe_component(manifest.get("version"), "asset version")
    if staging.parent.name != ".staging":
        raise AcquisitionError("candidate version must be owned by the asset .staging directory")
    atomic_write_json(staging / "manifest.json", manifest, backup_count=0, max_bytes=8 * 1024 * 1024)
    checked = validate_tree(staging, manifest)
    if not checked["ok"]:
        raise AcquisitionError("candidate validation failed: " + "; ".join(checked["errors"][:4]))
    versions = asset_root / "versions"
    final = versions / version
    versions.mkdir(parents=True, exist_ok=True)
    moved = False
    if final.exists():
        existing = validate_tree(final)
        if not existing["ok"]:
            raise AcquisitionError("published version exists but failed validation")
        existing_manifest = existing.get("manifest") or {}
        if (
            str(existing_manifest.get("asset_id") or "") != str(manifest.get("asset_id") or "")
            or str(existing_manifest.get("version") or "") != version
        ):
            raise AcquisitionError("published version identity conflicts with candidate manifest")
        immutable_fields = (
            "schema", "asset_id", "version", "source", "license",
            "compatibility", "payload_files", "payload_bytes", "files",
        )
        existing_contract = {key: existing_manifest.get(key) for key in immutable_fields}
        candidate_contract = {key: manifest.get(key) for key in immutable_fields}
        if existing_contract != candidate_contract:
            raise AcquisitionError(
                "published version conflicts with the candidate's immutable manifest"
            )
        shutil.rmtree(staging, ignore_errors=True)
        manifest = existing_manifest
    else:
        os.replace(staging, final)
        _fsync_directory(versions)
        moved = True
    try:
        if fault_hook:
            fault_hook("after_publish_before_activate", final)
        pointer = _activate(asset_root, final, manifest, fault_hook=fault_hook)
    except Exception:
        # A crash/fault after active.json was replaced is a committed publish:
        # retaining the now-active validated directory is mandatory.  Before
        # the pointer replacement, the candidate is still safe to remove.
        active = _read_json(asset_root / "active.json")
        active_rel = str(active.get("relative_path") or "")
        final_rel = final.relative_to(asset_root).as_posix()
        if moved and active_rel != final_rel:
            shutil.rmtree(final, ignore_errors=True)
        raise
    protected = {pointer.get("relative_path"), pointer.get("previous_relative_path")}
    version_entries, version_truncated, version_errors = _bounded_tree_entries(
        versions, max_entries=MAX_STATE_MARKERS, recursive=False
    )
    candidates = sorted(
        (path for path, is_dir in version_entries if is_dir),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    ) if not version_truncated and not version_errors else []
    keep = max(2, min(10, int(retain_versions)))
    retained = 0
    removed: list[str] = []
    for path in candidates:
        rel = path.relative_to(asset_root).as_posix()
        if rel in protected or retained < keep:
            retained += 1
            continue
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            removed.append(rel)
    response = {
        "ok": True,
        "asset_root": str(asset_root),
        "version_path": str(final),
        "pointer": pointer,
        "manifest": manifest,
        "removed_versions": removed,
    }
    if version_truncated or version_errors:
        response["retention_warning"] = (
            "version retention scan was incomplete; no old version was removed"
        )
    return response


def publish_version(
    asset_root: Path,
    staging: Path,
    manifest: dict[str, Any],
    *,
    retain_versions: int = 2,
    fault_hook: Callable[[str, Path], None] | None = None,
) -> dict[str, Any]:
    """Validate, publish, activate, and retain the last known-good version."""
    with _publication_lock(asset_root):
        return _publish_version_locked(
            asset_root,
            staging,
            manifest,
            retain_versions=retain_versions,
            fault_hook=fault_hook,
        )


def _activate_existing_version_locked(
    asset_root: Path,
    version_dir: Path,
    *,
    fault_hook: Callable[[str, Path], None] | None = None,
) -> dict[str, Any]:
    """Validate and atomically activate an already-published version."""
    asset_root = asset_root.resolve()
    version_dir = _inside(version_dir, asset_root)
    if version_dir.parent.name != "versions":
        raise AcquisitionError("active version must be a direct child of versions")
    checked = validate_tree(version_dir)
    if not checked.get("ok"):
        raise AcquisitionError("published version failed validation: " + "; ".join(checked.get("errors") or []))
    if str((checked.get("manifest") or {}).get("version") or "") != version_dir.name:
        raise AcquisitionError("published directory name does not match its manifest version")
    pointer = _activate(asset_root, version_dir, checked["manifest"], fault_hook=fault_hook)
    return {
        "ok": True,
        "asset_root": str(asset_root),
        "version_path": str(version_dir),
        "pointer": pointer,
        "manifest": checked["manifest"],
    }


def activate_existing_version(
    asset_root: Path,
    version_dir: Path,
    *,
    fault_hook: Callable[[str, Path], None] | None = None,
) -> dict[str, Any]:
    """Validate and atomically activate an already-published version."""
    with _publication_lock(asset_root):
        return _activate_existing_version_locked(
            asset_root,
            version_dir,
            fault_hook=fault_hook,
        )


def _rollback_active_locked(asset_root: Path) -> dict[str, Any]:
    asset_root = asset_root.resolve()
    current = _read_json(asset_root / "active.json")
    if current.get("schema") != ACQUISITION_SCHEMA:
        raise AcquisitionError("active optional-asset pointer is missing or invalid")
    previous = str(current.get("previous_relative_path") or "")
    if not previous:
        raise AcquisitionError("no previous optional-asset version is available")
    candidate = _inside(asset_root / Path(_safe_relative_path(previous)), asset_root)
    if candidate.parent.name != "versions":
        raise AcquisitionError("previous pointer must select a direct child of versions")
    checked = validate_tree(candidate)
    if not checked["ok"]:
        raise AcquisitionError("previous optional-asset version failed validation")
    current_asset_id = str(current.get("asset_id") or "")
    previous_asset_id = str((checked.get("manifest") or {}).get("asset_id") or "")
    if not current_asset_id or previous_asset_id != current_asset_id:
        raise AcquisitionError("previous optional-asset version belongs to a different asset")
    if str((checked.get("manifest") or {}).get("version") or "") != candidate.name:
        raise AcquisitionError("previous directory name does not match its manifest version")
    old = str(current.get("relative_path") or "")
    pointer = {
        "schema": ACQUISITION_SCHEMA,
        "asset_id": checked["manifest"].get("asset_id"),
        "version": checked["manifest"].get("version"),
        "relative_path": previous,
        "previous_relative_path": old,
        "activated_at": time.time(),
        "rollback": True,
    }
    atomic_write_json(asset_root / "active.json", pointer, backup_count=1, max_bytes=64 * 1024)
    return {"ok": True, "pointer": pointer, "version_path": str(candidate)}


def rollback_active(asset_root: Path) -> dict[str, Any]:
    """Atomically activate the previously verified version, if retained."""
    with _publication_lock(asset_root):
        return _rollback_active_locked(asset_root)


def deactivate_active(asset_root: Path) -> dict[str, Any]:
    """Deactivate an optional asset without deleting any validated version."""
    with _publication_lock(asset_root):
        root = asset_root.resolve()
        active = root / "active.json"
        pointer = _read_json(active)
        if not active.is_file():
            return {"ok": True, "deactivated": False, "pointer": pointer}
        inactive = root / "inactive.json"
        os.replace(active, inactive)
        _fsync_directory(root)
        return {
            "ok": True,
            "deactivated": True,
            "pointer": pointer,
            "inactive_pointer": str(inactive),
        }


def cleanup_incomplete(root: Path, *, older_than_seconds: float) -> dict[str, Any]:
    """Remove old owned staging/part artifacts; live lock holders are skipped."""

    root = root.resolve()
    cutoff = time.time() - max(0.0, float(older_than_seconds))
    removed: list[str] = []
    errors: list[str] = []
    live_locks: list[str] = []
    LOCKS_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        import bridge_storage
    except ImportError:
        bridge_storage = None
    if bridge_storage is not None:
        lock_walk = bridge_storage.WalkState()
        lock_markers = [
            path
            for path, is_dir in bridge_storage.bounded_walk(
                LOCKS_ROOT, lock_walk, recursive=False
            )
            if not is_dir and path.suffix.casefold() == ".lock"
        ]
        if lock_walk.truncated or lock_walk.errors:
            return {
                "removed": [],
                "errors": ["acquisition lock scan was incomplete"],
                "skipped_live_locks": [],
            }
    else:
        try:
            lock_markers = _bounded_marker_files(LOCKS_ROOT, ".lock")
        except AcquisitionError as exc:
            return {
                "removed": [],
                "errors": [str(exc)],
                "skipped_live_locks": [],
            }
    for marker in lock_markers:
        owner = _read_json(marker)
        if owner.get("pid") and _pid_alive(owner.get("pid")):
            live_locks.append(str(marker))
            continue
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            pass
    if live_locks:
        return {
            "removed": [],
            "errors": [],
            "skipped_live_locks": live_locks[:40],
        }
    if bridge_storage is not None:
        path_is_active = bridge_storage.path_is_active
    else:
        def path_is_active(_path: Path) -> bool:
            return False

    if bridge_storage is not None:
        artifact_walk = bridge_storage.WalkState()
        artifacts = [
            (path, is_dir)
            for path, is_dir in bridge_storage.bounded_walk(root, artifact_walk)
            if (
                (not is_dir and path.suffix.casefold() == ".part")
                or path.parent.name == ".staging"
            )
        ]
        if artifact_walk.truncated or artifact_walk.errors:
            return {
                "removed": [],
                "errors": ["incomplete-acquisition artifact scan was incomplete"],
                "skipped_live_locks": [],
            }
    else:
        entries, truncated, scan_errors = _bounded_tree_entries(root)
        if truncated or scan_errors:
            return {
                "removed": [],
                "errors": ["incomplete-acquisition artifact scan was incomplete"],
                "skipped_live_locks": [],
            }
        artifacts = [
            (path, is_dir)
            for path, is_dir in entries
            if (
                (not is_dir and path.suffix.casefold() == ".part")
                or path.parent.name == ".staging"
            )
        ]

    # Delete deepest paths first so a selected staging directory cannot make
    # a later child identity ambiguous.
    artifacts.sort(key=lambda row: len(row[0].parts), reverse=True)
    seen: set[str] = set()
    for path, is_dir in artifacts:
        key = str(path).casefold()
        if key in seen:
            continue
        seen.add(key)
        try:
            resolved = path.resolve()
            resolved.relative_to(root)
            if path.stat().st_mtime >= cutoff or path_is_active(path):
                continue
            if is_dir:
                shutil.rmtree(path)
            else:
                path.unlink()
            removed.append(str(path))
        except OSError as exc:
            errors.append(f"{path}: {exc}")
        except ValueError as exc:
            errors.append(f"{path}: {exc}")
    return {"removed": removed, "errors": errors[:40], "skipped_live_locks": []}
