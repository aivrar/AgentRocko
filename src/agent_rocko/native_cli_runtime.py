"""Portable, versioned CLI releases with atomic activation and reader leases.

Catalog packages remain the bootstrap fallback. A current stable release is
resolved on a requested update; its exact bytes are locked for that transaction,
not pinned as the target for later updates.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import uuid

from .bounded_json import read_bounded_json
from .qualified_native_component import validate_qualified_native_component_lock

CLI_NAMES = {"cli.codex": "codex", "cli.grok": "grok", "cli.antigravity": "agy"}
MAX_DOCUMENT = 128 * 1024
# A call that starts while cleanup or an activation renames a release waits this long for the lock, not forever.
EXECUTION_WAIT_SECONDS = 2.0
MAX_RELEASE_BYTES = 2 * 1024 * 1024 * 1024
PHASES = frozenset({"not_checked", "checking", "downloading", "verifying", "activating",
                    "current", "updated", "deferred", "failed", "cancelled"})


def sync_directory(path: Path) -> None:
    # Directory fsync is POSIX-only; file fsync and atomic replacement remain.
    if os.name != "posix":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_document(path: Path, value: dict | list, *, max_bytes=MAX_DOCUMENT) -> None:
    encoded = json.dumps(value, sort_keys=True, allow_nan=False).encode("utf-8")
    if len(encoded) > max_bytes:
        raise ValueError("CLI runtime document exceeds its bound")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("CLI runtime document must not follow a symlink")
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".write-")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


class NativeCliRuntimeStore:
    def __init__(self, state_root: Path | str):
        self.root = Path(state_root).absolute() / "component-updates" / "runtimes"

    def directory(self, component: str, *, create=True) -> Path:
        if component not in CLI_NAMES:
            raise ValueError("unsupported automatic CLI component")
        directory = self.root / component
        # Check before resolve: a symlink must not redefine the managed boundary.
        for path in (self.root.parent, self.root, directory):
            if path.is_symlink():
                raise ValueError("CLI runtime directory must not be a symlink")
        if create:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return directory

    def record(self, component: str) -> dict | None:
        path = self.directory(component, create=False) / "active.json"
        if not path.exists():
            return None
        if path.is_symlink():
            raise ValueError("CLI active record must not be a symlink")
        value = read_bounded_json(path, max_bytes=MAX_DOCUMENT)
        if not isinstance(value, dict) or set(value) != {"schema_version", "current", "previous"} or type(value["schema_version"]) is not int or value["schema_version"] != 1:
            raise ValueError("invalid CLI active record")
        for index, entry in enumerate((value["current"], value["previous"])):
            if index == 1 and entry is None:
                continue
            if not isinstance(entry, dict) or set(entry) - {"installed_at_ns"} != {"directory", "lock"}:
                raise ValueError("invalid CLI release record")
            if "installed_at_ns" in entry and (type(entry["installed_at_ns"]) is not int or entry["installed_at_ns"] < 1):
                raise ValueError("invalid CLI install time")
            lock = validate_qualified_native_component_lock(entry["lock"])
            if lock.component_id != component or entry["directory"] != "release-" + lock.artifact_sha256:
                raise ValueError("CLI release identity differs from its record")
            tree = self.directory(component) / entry["directory"]
            if tree.is_symlink() or not tree.is_dir():
                raise ValueError("CLI release tree is unavailable")
        return value

    @contextmanager
    def lock(self, component: str, *, writer: bool = False, update: bool = False, wait_seconds: float = 0.0):
        import fcntl
        path = self.directory(component) / ("update.lock" if update else "execution.lock")
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            # Never queue behind a long inference or block the UI. Readers coexist;
            # a busy activation is deferred with the working release unchanged.
            # A short wait polls; it never blocks behind a long hold.
            mode = (fcntl.LOCK_EX if writer else fcntl.LOCK_SH) | fcntl.LOCK_NB
            deadline = time.monotonic() + wait_seconds
            while True:
                try:
                    fcntl.flock(descriptor, mode)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            yield
        finally:
            os.close(descriptor)

    @contextmanager
    def execution(self, component: str, fallback: str):
        with self.lock(component, wait_seconds=EXECUTION_WAIT_SECONDS):
            record = self.record(component)
            if record is None:
                yield fallback
                return
            entry = record["current"]
            executable = self.directory(component) / entry["directory"] / entry["lock"]["probe"]["executable"]
            if executable.is_symlink() or not executable.is_file() or not os.access(executable, os.X_OK):
                raise ValueError("active CLI executable is unavailable")
            yield str(executable)

    def clean_staging(self, component: str, *, keep_download: bool = False) -> None:
        """Called under the update lock. No call runs from staging, so live calls don't matter.

        keep_download keeps a verified archive for a retry, and drops anything unverified.
        """
        directory = self.directory(component)
        work = directory / "staging"
        if work.is_symlink() or (work.exists() and not work.is_dir()):
            raise ValueError("unsafe CLI staging directory")
        if not work.exists():
            return
        if keep_download and (work / "download.json").is_file() and (work / "download").is_file():
            for name in ("tree", "probe-home"):
                path = work / name
                if path.is_symlink():
                    raise ValueError("unsafe CLI staging directory")
                if path.exists():
                    shutil.rmtree(path)
        else:
            shutil.rmtree(work)
        sync_directory(directory)

    def prune(self, component: str, keep: set[str]) -> bool:
        """Remove old releases only while no call holds the execution lock.

        Called under the update lock. Best effort: a release a running call may
        use stays until later, and a cleanup fault never fails an update. Folders
        are renamed under the lock and deleted after it, so a new call is held
        off for one rename, not for the whole delete.
        """
        directory = self.directory(component)
        try:
            with self.lock(component, writer=True):
                self.clean(component, keep)
            for path in directory.glob("retired-*"):
                if re.fullmatch(r"retired-[0-9a-f]{32}", path.name) and path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
            return True
        except (OSError, ValueError):
            return False

    def prune_unused(self, component: str) -> bool:
        """Housekeeping with no network and no update: drop what the record no longer names.

        Staging stays: it may hold a verified download kept for a retry, and the
        next update clears anything else in it.
        """
        with self.lock(component, writer=True, update=True):
            record = self.record(component)
            if record is None:
                return False
            return self.prune(component, {"staging"} | {entry["directory"] for entry in (record["current"], record["previous"])
                                          if entry is not None})

    def clean(self, component: str, keep: set[str]) -> None:
        """Called under both update and exclusive execution locks only. Renames; prune deletes."""
        directory = self.directory(component)
        for path in directory.iterdir():
            if path.name in keep:
                continue
            if re.fullmatch(r"release-[0-9a-f]{64}", path.name) or path.name == "staging":
                if path.is_symlink() or not path.is_dir() or path.parent != directory:
                    raise ValueError("unsafe CLI cleanup target")
                os.replace(path, directory / ("retired-" + uuid.uuid4().hex))
        sync_directory(directory)

    def activate(self, component: str, tree: Path, lock: dict) -> bool:
        """Called under the update lock. Running calls keep their own release
        folder and new calls get the new one, so this never waits for a call."""
        validated = validate_qualified_native_component_lock(lock)
        if validated.component_id != component:
            raise ValueError("CLI activation component differs")
        directory = self.directory(component)
        if tree != directory / "staging" / "tree" or tree.is_symlink():
            raise ValueError("CLI activation tree is outside staging")
        record = self.record(component)
        current = None if record is None else record["current"]
        name = "release-" + validated.artifact_sha256
        destination = directory / name
        if destination.exists():
            # It may be a complete pre-publication tree left by power loss.
            from .qualified_native_component import verify_qualified_native_component_tree
            verify_qualified_native_component_tree(validated, destination)
        else:
            os.replace(tree, destination)
            sync_directory(directory)
        previous = current if current is not None and current["directory"] != name else (record or {}).get("previous")
        write_document(directory / "active.json", {
            "schema_version": 1, "current": {"directory": name, "lock": lock, "installed_at_ns": time.time_ns()},
            "previous": previous,
        })
        keep = {name}
        if previous is not None:
            keep.add(previous["directory"])
        self.clean_staging(component)
        return self.prune(component, keep)


def copy_hashed(source, destination: Path, maximum: int) -> tuple[int, str]:
    size = 0
    digest = hashlib.sha256()
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with destination.open("xb") as output:
        while chunk := source.read(min(1024 * 1024, maximum - size + 1)):
            size += len(chunk)
            if size > maximum:
                raise ValueError("CLI payload exceeds its byte bound")
            output.write(chunk)
            digest.update(chunk)
        output.flush()
        os.fsync(output.fileno())
    if size == 0:
        raise ValueError("CLI payload is empty")
    return size, digest.hexdigest()
