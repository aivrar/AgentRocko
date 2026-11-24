"""Baby step 8 (W2, W2a): one home for the large files AR built that an install needs (runtime packages, Python wheels
and pack assets) when they are not inside the app image.

On unless AR_PAYLOAD_HOME is 0 (then every reader behaves exactly as before). A reader still looks in its own homes
inside the image first, as before (P5); only a file found in none of them comes here. The order is:
  1. the store: one content-addressed folder by sha256 (the native acquirer's cache, <cache>/artifacts/sha256/...);
  2. the AR payload folder: the setting, else this installation's own config/product folder as the guardian passes it;
  3. the AR payload address, empty unless set.
A file with its own https address in its lock keeps its own downloader; it never comes here.

The store is opened once per fetch and every folder, file, rename and removal in it is done relative to held folder
descriptors, with no link followed. A store file has exactly one link (a hard-linked copy is not used). Every copy-in
is size- and hash-checked before it is published; it is written under a part name and moved into place only once
checked, so a partial file never sits under a final name; a part left by a process that died is removed under the
same lock. The renamed-from and renamed-into folders, and every folder newly made, are synced. Two installs asking for
the same file at once take one lock per sha256 (across processes and threads) and end with one good file. A reader
still checks the file itself after a fetch. A refusal names the file and says where the person can put it. One log
row per fetch (source, bytes, seconds) and per refusal (a reason word); no path and no address in a row. Nothing is
made on disk when no source could have the file."""

from __future__ import annotations

import collections
import hashlib
import http.client
import os
import re
import secrets
import stat
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping
from urllib.parse import quote

ENABLE_ENV = "AR_PAYLOAD_HOME"
KINDS = ("native-artifacts", "python-wheels", "component-pack-assets")
PRODUCT_PREFIX = ("config", "product")
CHUNK_BYTES = 1024 * 1024
# W2a C4: the address is judged by progress, not by a total time. A large file on a slow link may take an hour; a
# stalled one must not hold an install. In any PROGRESS_WINDOW_SECONDS at least PROGRESS_FLOOR_BYTES must arrive:
# 64 KiB a minute is far below any working link, yet far above a server that trickles bytes to keep a socket open.
# One read that waits READ_TIMEOUT_SECONDS for its first byte is a stall as well (the socket's own timeout).
PROGRESS_WINDOW_SECONDS = 60.0
PROGRESS_FLOOR_BYTES = 64 * 1024
READ_TIMEOUT_SECONDS = 60
LOCK_POLL_SECONDS = 0.2  # W2b: how often a cancellable wait on another install's lock looks again.
_DIGEST = re.compile(r"[0-9a-f]{64}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+=@-]{0,254}")
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_DIR = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | _NOFOLLOW | _CLOEXEC
_READ_ERRORS = (OSError, http.client.HTTPException, ValueError)

# W2a C5: what the catalog and the review say about a file the payload home would provide. Cheap: stat calls only.
STATE_WORDS = {
    "in_store": "In AR's file store; it was checked when it was copied in and is checked again at install.",
    "folder_unhashed": "A file of the right size is in the AR payload folder; it is not hashed yet and is checked "
                       "at install.",
    "address_only": "Not on this computer: it will be fetched from the AR payload address and checked at install.",
    "missing": "Not on this computer, and no AR payload address is set.",
}


class PayloadRefused(RuntimeError):
    """A payload file could not be had. reason is one plain word for the log; the text is for the person."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class PayloadFile:
    """One file by its place in the payload folder (<kind>/<name...>), its sha256 and its exact size."""

    relative: str
    sha256: str
    size: int

    def __post_init__(self) -> None:
        parts = PurePosixPath(self.relative).parts
        if (len(parts) < 2 or parts[0] not in KINDS or PurePosixPath(self.relative).as_posix() != self.relative
                or any(not _NAME.fullmatch(part) for part in parts[1:])):
            raise ValueError("payload file place is not a plain path under a payload kind")
        if not isinstance(self.sha256, str) or not _DIGEST.fullmatch(self.sha256):
            raise ValueError("payload file sha256 is invalid")
        if type(self.size) is not int or self.size < 0:
            raise ValueError("payload file size is invalid")

    @classmethod
    def from_product_path(cls, path: str, sha256: str, size: int) -> "PayloadFile | None":
        """A product-relative path such as config/product/python-wheels/x.whl; None when it is not a payload file."""
        parts = PurePosixPath(path).parts
        if len(parts) < 4 or parts[:2] != PRODUCT_PREFIX or parts[2] not in KINDS:
            return None
        return cls("/".join(parts[2:]), sha256, size)

    @property
    def name(self) -> str:
        return PurePosixPath(self.relative).name

    @property
    def kind(self) -> str:
        return PurePosixPath(self.relative).parts[0]


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """W2a M1: on by default; AR_PAYLOAD_HOME=0 turns it off."""
    return (os.environ if environ is None else environ).get(ENABLE_ENV, "").strip() != "0"


def _folder_from_setting(value: str) -> Path | None:
    """The AR payload folder as this process sees it: a Windows path under /mnt/<drive>, or an absolute POSIX path."""
    from .harness_settings import payload_folder
    value = value.strip()
    if value.startswith("/"):
        pure = PurePosixPath(value)
        if any(part in {".", ".."} for part in pure.parts) or "\x00" in value:
            return None
        return Path(pure)
    try:
        folder = payload_folder(value)
    except ValueError:
        return None
    return Path("/mnt", folder[0].lower(), *folder[3:].split("\\"))


def default_folder(environ: Mapping[str, str]) -> Path | None:
    """This installation's own config/product folder, from the source-update root the guardian passes in
    (<installation>/guardian-state/application-source); None when it is not passed. A copy on another drive finds its
    own, because the guardian passes that copy's folder."""
    control = environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT", "").strip()
    if not control:
        return None
    control_path = Path(control)
    if control_path.name != "application-source" or control_path.parent.name != "guardian-state":
        return None
    return control_path.parent.parent / "config" / "product"


def _check_cancelled(cancelled: Callable[[], bool] | None, item: PayloadFile) -> None:
    if cancelled is not None and cancelled():
        raise PayloadRefused("cancelled", f"getting {item.name} was cancelled")


def _link_refusal(error: OSError | None = None) -> PayloadRefused:
    detail = f" ({type(error).__name__})" if error is not None else ""
    return PayloadRefused("link", f"a payload store folder or file is a link, or not what it should be{detail}")


class _Descriptors:
    """Folder descriptors held for one fetch; all closed at the end."""

    def __init__(self) -> None:
        self.held: list[int] = []

    def keep(self, descriptor: int) -> int:
        self.held.append(descriptor)
        return descriptor

    def close(self) -> None:
        while self.held:
            try:
                os.close(self.held.pop())
            except OSError:
                pass


# F21: the folder refusals that mean "not the locked file" (the address may still have it); a link or a read fault is
# not passed over.
_NOT_THE_FILE = frozenset({"hash_differs", "size_differs", "too_large"})


class PayloadHome:
    def __init__(self, store_root: str | Path, *, folder: Path | None, address: str | None,
                 operation_log: Any = None, opener: Any = None, clock: Callable[[], float] = time.monotonic,
                 folder_from_setting: bool = False, progress_window: float = PROGRESS_WINDOW_SECONDS,
                 progress_floor: int = PROGRESS_FLOOR_BYTES) -> None:
        self.store_root = Path(os.path.abspath(os.fspath(store_root)))
        self.folder = folder
        self.address = address
        self.operation_log = operation_log
        self.clock = clock
        self.folder_from_setting = folder_from_setting
        self.progress_window = progress_window
        self.progress_floor = progress_floor
        if opener is None:
            class _NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *args: Any, **kwargs: Any) -> None:
                    return None  # A redirect is refused: the address names the file itself.
            opener = urllib.request.build_opener(_NoRedirect)
        self.opener = opener

    @classmethod
    def from_environment(cls, *, store_root: str | Path | None = None, operation_log: Any = None,
                         environ: Mapping[str, str] | None = None) -> "PayloadHome | None":
        """None when AR_PAYLOAD_HOME is 0. The store defaults to <AR_CACHE_ROOT>/artifacts, the native cache."""
        from .harness_settings import PAYLOAD_ADDRESS_ENV, PAYLOAD_FOLDER_ENV, payload_address
        environ = os.environ if environ is None else environ
        if not enabled(environ):
            return None
        if store_root is None:
            store_root = Path(environ.get("AR_CACHE_ROOT", "/var/cache/agent-rocko")) / "artifacts"
        ignored = []
        folder, from_setting = None, False
        if environ.get(PAYLOAD_FOLDER_ENV, "").strip():
            folder, from_setting = _folder_from_setting(environ[PAYLOAD_FOLDER_ENV]), True
            if folder is None:
                ignored.append("folder_invalid")
        if folder is None:
            folder, from_setting = default_folder(environ), False
        address = None
        if environ.get(PAYLOAD_ADDRESS_ENV, "").strip():
            try:
                address = payload_address(environ[PAYLOAD_ADDRESS_ENV])
            except ValueError:
                ignored.append("address_invalid")
        home = cls(store_root, folder=folder, address=address, operation_log=operation_log,
                   folder_from_setting=from_setting)
        for reason in ignored:
            home._row("WARNING", "components.payload.setting_ignored", "A payload setting was not usable; "
                      "AR goes on without it", "refused", {"reason": reason})
        return home

    # --- reading (no change on disk) -------------------------------------------------------------------------------
    def store_path(self, item: PayloadFile) -> Path:
        return self.store_root / "sha256" / item.sha256 / item.name

    @staticmethod
    def _plain_file(root: Path, parts: tuple[str, ...]) -> Path | None:
        """root/parts when root and every step below it is a real folder and the last a real file; None when missing.
        A link anywhere at or below root is a refusal. (The payload folder: read only, never written.)"""
        current = root
        for index, part in enumerate((None, *parts)):
            if part is not None:
                current = current / part
            try:
                mode = current.lstat().st_mode
            except FileNotFoundError:
                return None
            if stat.S_ISLNK(mode) or (hasattr(current, "is_junction") and current.is_junction()):
                raise PayloadRefused("link", "a link was found where a payload file was looked for")
            last = index == len(parts)
            if (last and not stat.S_ISREG(mode)) or (not last and not stat.S_ISDIR(mode)):
                return None
        return current

    def _store_entry(self, item: PayloadFile) -> os.stat_result | None:
        """The store file's own status, through folder descriptors; None when any step is missing. A link is a
        refusal."""
        held = _Descriptors()
        try:
            try:
                folder = held.keep(os.open(self.store_root, _DIR))
                for part in ("sha256", item.sha256):
                    folder = held.keep(os.open(part, _DIR, dir_fd=folder))
                status = os.stat(item.name, dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                return None
            except OSError as error:
                raise _link_refusal(error) from None
            if stat.S_ISLNK(status.st_mode):
                raise _link_refusal()
            return status
        finally:
            held.close()

    def _store_hit(self, item: PayloadFile) -> bool:
        """A store copy of the right size, a regular file with exactly one link (W2a C6)."""
        status = self._store_entry(item)
        return (status is not None and stat.S_ISREG(status.st_mode) and status.st_size == item.size
                and status.st_nlink == 1)

    def _folder_hit(self, item: PayloadFile) -> Path | None:
        if self.folder is None:
            return None
        path = self._plain_file(self.folder, PurePosixPath(item.relative).parts)
        return path if path is not None and path.lstat().st_size == item.size else None

    def locate(self, item: PayloadFile) -> Path | None:
        """The store's or the folder's copy when its size is right (no copy, no hashing); None otherwise. For the
        catalog and the review; an install uses fetch, which hashes."""
        try:
            return self.store_path(item) if self._store_hit(item) else self._folder_hit(item)
        except (PayloadRefused, OSError):
            return None

    def available(self, item: PayloadFile) -> bool:
        """Whether an install could have the file: in the store or the folder, or an address is set."""
        return self.locate(item) is not None or self.address is not None

    def state(self, item: PayloadFile) -> str:
        """W2a C5: in_store, folder_unhashed, address_only or missing (STATE_WORDS says each in plain words). Stat
        calls only: no network, no hashing. A link where a file was looked for counts as no copy."""
        try:
            return self._state(item)
        except (PayloadRefused, OSError):
            return "address_only" if self.address is not None else "missing"

    def _state(self, item: PayloadFile) -> str:
        if self._store_hit(item):  # A wrong-size or linked store entry is no copy: the fetch replaces it.
            return "in_store"
        if self._folder_hit(item) is not None:
            return "folder_unhashed"
        return "address_only" if self.address is not None else "missing"

    # --- fetching ----------------------------------------------------------------------------------------------------
    def fetch(self, item: PayloadFile, cancelled: Callable[[], bool] | None = None) -> Path:
        """The checked store copy of item, copied in from the folder or the address when the store lacks it.
        cancelled (W2b), when given, is asked once per chunk and while waiting on the file's lock; a cancel is a
        refusal "cancelled" with the part file removed and nothing published."""
        started = self.clock()
        try:
            if self._state(item) == "missing":  # No source could have it: nothing is made on disk. A link refuses.
                raise PayloadRefused("not_found", self.refusal_text(item))
            held = _Descriptors()
            try:
                root = held.keep(self._open_store_root())
                with self._digest_lock(root, item, cancelled):
                    source, copied = self._fetch_locked(root, held, item, cancelled)
            finally:
                held.close()
        except PayloadRefused as refusal:
            self._row("WARNING", "components.payload.refused", "A payload file could not be had", "refused",
                      {"reason": refusal.reason, "kind": item.kind, "file": item.name, "sha256": item.sha256[:16]})
            raise
        self._row("INFO", "components.payload.fetched", "A payload file is ready in the store", "passed",
                  {"source": source, "kind": item.kind, "file": item.name, "sha256": item.sha256[:16],
                   "bytes": copied, "seconds": round(self.clock() - started, 3)})
        return self.store_path(item)

    def _fetch_locked(self, root: int, held: _Descriptors, item: PayloadFile,
                      cancelled: Callable[[], bool] | None = None) -> tuple[str, int]:
        status = self._store_entry(item)
        if status is not None:
            digest_folder = self._subfolder(held, self._subfolder(held, root, "sha256"), item.sha256)
            if (stat.S_ISREG(status.st_mode) and status.st_size == item.size and status.st_nlink == 1
                    and self._store_digest(digest_folder, item) == item.sha256):
                return "store", 0
            # A wrong, linked or odd store entry is never used; the next source replaces it.
            try:
                os.unlink(item.name, dir_fd=digest_folder)
            except IsADirectoryError:
                raise _link_refusal() from None
        downloads = self._subfolder(held, root, ".downloads")
        prefix = item.sha256 + "."
        for name in os.listdir(downloads):
            if name.startswith(prefix) and name.endswith(".part"):
                try:
                    os.unlink(name, dir_fd=downloads)  # Under the lock, any part of this sha256 is a dead writer's.
                except FileNotFoundError:
                    pass
        if self._folder_hit(item) is not None:
            parts = PurePosixPath(item.relative).parts
            try:
                self._copy_in(root, held, downloads, item, "folder", lambda: self._open_beneath(self.folder, parts),
                              cancelled)
                return "folder", item.size
            except PayloadRefused as refusal:
                if refusal.reason not in _NOT_THE_FILE or self.address is None:
                    raise
                # F21: a folder copy that is not the locked file is passed over and the address is tried; one row,
                # as today's refusals (its part file is already removed).
                self._row("WARNING", "components.payload.refused", "A payload file could not be had", "refused",
                          {"reason": refusal.reason, "kind": item.kind, "file": item.name,
                           "sha256": item.sha256[:16], "source": "folder"})
        if self.address is not None:
            self._copy_in(root, held, downloads, item, "address", self._open_address(item), cancelled)
            return "address", item.size
        raise PayloadRefused("not_found", self.refusal_text(item))

    def refusal_text(self, item: PayloadFile) -> str:
        where = ("the AR payload folder you set" if self.folder_from_setting
                 else "the AR payload folder (Settings, Harness startup; by default this installation's config\\product "
                      "folder)")
        return (f"{item.name} is not here: put it in the {item.kind} folder of {where}, or set the AR payload address "
                f"to a place that has it. It must be the exact file ({item.size} bytes, sha256 {item.sha256[:16]}...).")

    def _copy_in(self, root: int, held: _Descriptors, downloads: int, item: PayloadFile, source: str,
                 opener: Callable[[], Any], cancelled: Callable[[], bool] | None = None) -> None:
        part = f"{item.sha256}.{secrets.token_hex(8)}.part"
        descriptor = os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _NOFOLLOW | _CLOEXEC, 0o600,
                             dir_fd=downloads)
        published = False
        try:
            digest, written = hashlib.sha256(), 0
            window = collections.deque([(self.clock(), 0)])
            with opener() as stream:
                while written < item.size:  # W2a C4: stop at the exact size.
                    _check_cancelled(cancelled, item)
                    chunk = self._read(stream, min(CHUNK_BYTES, item.size - written), item, source)
                    if not chunk:
                        break
                    written += len(chunk)
                    digest.update(chunk)
                    view = memoryview(chunk)
                    while view:
                        view = view[os.write(descriptor, view):]
                    self._watch_progress(window, written, item, source)
                if written == item.size and self._read(stream, 1, item, source):  # One short extra read.
                    raise PayloadRefused("too_large", f"{item.name} from the {source} is larger than its lock")
            os.fsync(descriptor)
            if written != item.size:
                raise PayloadRefused("size_differs", f"{item.name} from the {source} has {written} bytes, not "
                                     f"{item.size}")
            if digest.hexdigest() != item.sha256:
                raise PayloadRefused("hash_differs", f"{item.name} from the {source} is not the exact file its lock "
                                     "names (sha256 differs)")
            digest_folder = self._subfolder(held, self._subfolder(held, root, "sha256"), item.sha256)
            os.replace(part, item.name, src_dir_fd=downloads, dst_dir_fd=digest_folder)
            published = True
            os.fsync(digest_folder)  # W2a C7: the folder renamed into, and the folder renamed from.
            os.fsync(downloads)
            if os.fstat(descriptor).st_nlink != 1:  # W2a C6: a freshly published store file has one link.
                os.unlink(item.name, dir_fd=digest_folder)
                raise PayloadRefused("link", f"{item.name} gained another link while it was published")
        finally:
            os.close(descriptor)
            if not published:
                try:
                    os.unlink(part, dir_fd=downloads)
                except FileNotFoundError:
                    pass

    @staticmethod
    def _read(stream: Any, size: int, item: PayloadFile, source: str) -> bytes:
        """W2a C4: every read-time failure is a refusal with a reason word. read1 returns what has arrived (one raw
        read) rather than waiting for the whole size, so the progress window sees a slow source as it trickles."""
        try:
            return (getattr(stream, "read1", None) or stream.read)(size)
        except _READ_ERRORS as error:
            raise PayloadRefused("read_failed", f"{item.name}: reading it from the {source} failed "
                                 f"({type(error).__name__})") from None

    def _watch_progress(self, window: collections.deque, written: int, item: PayloadFile, source: str) -> None:
        """W2a C4: a sliding window: at least progress_floor bytes in any progress_window seconds."""
        now = self.clock()
        window.append((now, written))
        while len(window) >= 2 and window[1][0] <= now - self.progress_window:
            window.popleft()
        oldest_time, oldest_written = window[0]
        if oldest_time <= now - self.progress_window and written - oldest_written < self.progress_floor:
            raise PayloadRefused("stalled", f"{item.name} from the {source} stopped making progress (under "
                                 f"{self.progress_floor // 1024} KiB in {int(self.progress_window)} seconds)")

    @staticmethod
    def _open_beneath(root: Path, parts: tuple[str, ...]) -> Any:
        """root/parts opened one step at a time from the folder before it, never following a link at any step."""
        try:
            folder = os.open(root, _DIR)
            try:
                for part in parts[:-1]:
                    inner = os.open(part, _DIR, dir_fd=folder)
                    os.close(folder)
                    folder = inner
                descriptor = os.open(parts[-1], os.O_RDONLY | _NOFOLLOW | _CLOEXEC, dir_fd=folder)
            finally:
                os.close(folder)
        except OSError as error:
            raise PayloadRefused("link", "a payload file or a folder above it is a link or changed while it was "
                                 f"opened ({type(error).__name__})") from None
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise PayloadRefused("link", "a payload file is not a regular file")
        return os.fdopen(descriptor, "rb")

    def _open_address(self, item: PayloadFile) -> Callable[[], Any]:
        url = self.address + "/" + quote(item.relative, safe="/")

        def opener() -> Any:
            try:
                response = self.opener.open(urllib.request.Request(url, headers={"Accept-Encoding": "identity"}),
                                            timeout=READ_TIMEOUT_SECONDS)
            except urllib.error.HTTPError as error:
                error.close()
                reason = "not_found" if error.code == 404 else "redirect" if 300 <= error.code < 400 else "address_failed"
                text = (self.refusal_text(item) if reason == "not_found"
                        else f"{item.name}: the AR payload address answered {error.code}")
                raise PayloadRefused(reason, text) from None
            except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
                raise PayloadRefused("address_failed", f"{item.name}: the AR payload address could not be reached "
                                     f"({type(error).__name__})") from None
            length = response.headers.get("Content-Length")
            if length is not None and length.strip().isdigit() and int(length) != item.size:
                response.close()
                raise PayloadRefused("size_differs", f"{item.name} at the AR payload address has {int(length)} "
                                     f"bytes, not {item.size}")
            return response
        return opener

    @staticmethod
    def _store_digest(digest_folder: int, item: PayloadFile) -> str:
        digest = hashlib.sha256()
        try:
            descriptor = os.open(item.name, os.O_RDONLY | _NOFOLLOW | _CLOEXEC, dir_fd=digest_folder)
        except OSError as error:
            raise _link_refusal(error) from None
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise _link_refusal()
            while chunk := stream.read(CHUNK_BYTES):
                digest.update(chunk)
        return digest.hexdigest()

    # --- store folders -----------------------------------------------------------------------------------------------
    def _open_store_root(self) -> int:
        """The store root, made with its missing parents when needed (each new folder's parent synced, W2a C7), then
        opened once without following a link."""
        missing, current = [], self.store_root
        while not os.path.lexists(current) and current != current.parent:
            missing.append(current)
            current = current.parent
        for path in reversed(missing):
            try:
                os.mkdir(path, 0o700)
            except FileExistsError:
                continue
            self._sync_folder(path.parent)
        try:
            return os.open(self.store_root, _DIR)
        except OSError as error:
            raise _link_refusal(error) from None

    def _subfolder(self, held: _Descriptors, parent: int, name: str) -> int:
        """parent/name as a held descriptor, made when missing (parent synced after); a link is a refusal."""
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        else:
            os.fsync(parent)
        try:
            return held.keep(os.open(name, _DIR, dir_fd=parent))
        except OSError as error:
            raise _link_refusal(error) from None

    @staticmethod
    def _sync_folder(path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY | _CLOEXEC)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    class _Lock:
        """W2a C3: one lock file per sha256 under .locks, opened relative to the held .locks descriptor; it must be a
        regular file with one link, owned by AR's user. Each entry opens it anew, so flock holds between threads of one
        process as between processes."""

        def __init__(self, home: "PayloadHome", root: int, item: PayloadFile,
                     cancelled: Callable[[], bool] | None = None) -> None:
            self.home, self.root, self.item, self.cancelled = home, root, item, cancelled

        def __enter__(self) -> None:
            try:
                import fcntl  # Linux, where AR runs; imported here so the module loads anywhere.
            except ImportError:
                raise PayloadRefused("lock_unsupported", "payload files can't be locked on this system") from None
            held = _Descriptors()
            try:
                locks = self.home._subfolder(held, self.root, ".locks")
                self.descriptor = os.open(f"{self.item.sha256}.lock", os.O_CREAT | os.O_RDWR | _NOFOLLOW | _CLOEXEC,
                                          0o600, dir_fd=locks)
            except OSError as error:
                raise _link_refusal(error) from None
            finally:
                held.close()
            try:
                status = os.fstat(self.descriptor)
                if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1 or status.st_uid != os.geteuid():
                    raise PayloadRefused("lock_unsafe", "a payload lock file is not a plain file of AR's own")
                try:
                    if self.cancelled is None:
                        fcntl.flock(self.descriptor, fcntl.LOCK_EX)
                    else:  # W2b: waiting on another install's copy can be cancelled.
                        while True:
                            try:
                                fcntl.flock(self.descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                break
                            except BlockingIOError:
                                _check_cancelled(self.cancelled, self.item)
                                time.sleep(LOCK_POLL_SECONDS)
                except OSError as error:
                    raise PayloadRefused("lock_failed", f"a payload lock could not be taken "
                                         f"({type(error).__name__})") from None
            except BaseException:
                os.close(self.descriptor)
                raise

        def __exit__(self, *exc: Any) -> None:
            import fcntl
            try:
                fcntl.flock(self.descriptor, fcntl.LOCK_UN)
            finally:
                os.close(self.descriptor)

    def _digest_lock(self, root: int, item: PayloadFile,
                     cancelled: Callable[[], bool] | None = None) -> "PayloadHome._Lock":
        return PayloadHome._Lock(self, root, item, cancelled)

    def _row(self, level: str, event_type: str, message: str, outcome: str, details: Mapping[str, Any]) -> None:
        if self.operation_log is None:
            return
        try:
            self.operation_log.emit(level=level, event_type=event_type, component="payload-home", message=message,
                                    details=dict(details), outcome=outcome, durable=True)
        except Exception:  # noqa: BLE001 - a log row that can't be written never stops an install (counted there).
            pass
