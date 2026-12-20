"""Install the checksum-pinned Node interpreter and license, without npm."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import tarfile
import tempfile
import time
import urllib.request

from agent_rocko.javascript_runtime import (
    NODE_ARCHIVE, NODE_ARCHIVE_SHA256, NODE_ARCHIVE_URL, NODE_FILES, NODE_ROOT,
    NODE_VERSION, verify_javascript_runtime,
)

MAX_ARCHIVE_BYTES = 80 * 1024 * 1024


def install(archive: Path, destination: Path = NODE_ROOT) -> str:
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        verify_javascript_runtime(destination)
        return "verified_existing"
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    if parent.resolve(strict=True) != parent:
        raise ValueError("JavaScript runtime installation parent is unsafe")
    lock_fd = os.open(parent / ".install.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(lock_fd, "r+b") as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("JavaScript runtime installation lock is unsafe")
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        if destination.exists() or destination.is_symlink():
            verify_javascript_runtime(destination)
            return "verified_existing"
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(archive, flags)
        with os.fdopen(descriptor, "rb") as source:
            metadata = os.fstat(source.fileno())
            if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= MAX_ARCHIVE_BYTES:
                raise ValueError("JavaScript runtime archive is missing or exceeds its bound")
            if hasattr(os, "O_NONBLOCK") and hasattr(fcntl, "F_GETFL"):
                fcntl.fcntl(source.fileno(), fcntl.F_SETFL, fcntl.fcntl(source.fileno(), fcntl.F_GETFL) & ~os.O_NONBLOCK)
            digest = hashlib.sha256()
            length = 0
            while chunk := source.read(256 * 1024):
                length += len(chunk)
                if length > MAX_ARCHIVE_BYTES:
                    raise ValueError("JavaScript runtime archive exceeds its bound")
                digest.update(chunk)
            if length != metadata.st_size or digest.hexdigest() != NODE_ARCHIVE_SHA256:
                raise ValueError("JavaScript runtime archive checksum differs from its lock")
            source.seek(0)
            with tempfile.TemporaryDirectory(prefix=".install-", dir=parent) as temporary:
                stage = Path(temporary) / NODE_VERSION
                stage.mkdir(mode=0o755)
                with tarfile.open(fileobj=source, mode="r:xz") as package:
                    for name, (size, _) in NODE_FILES.items():
                        relative = "bin/node" if name == "node" else name
                        member = package.getmember(f"node-{NODE_VERSION}-linux-x64/{relative}")
                        if not member.isfile() or member.size != size:
                            raise ValueError("JavaScript runtime archive member differs from its lock")
                        with package.extractfile(member) as contents, (stage / name).open("xb") as output:
                            remaining = size
                            while remaining:
                                chunk = contents.read(min(256 * 1024, remaining))
                                if not chunk:
                                    raise ValueError("JavaScript runtime archive member is truncated")
                                output.write(chunk)
                                remaining -= len(chunk)
                            output.flush()
                            os.fchmod(output.fileno(), 0o755 if name == "node" else 0o644)
                            os.fsync(output.fileno())
                verify_javascript_runtime(stage)
                os.replace(stage, destination)
                directory_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
    return "installed"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("/var/cache/agent-rocko") / NODE_ARCHIVE)
    parser.add_argument("--download", action="store_true", help="Allow a pinned download for explicit image builds")
    args = parser.parse_args()
    if NODE_ROOT.exists() or NODE_ROOT.is_symlink():
        verify_javascript_runtime()
        print("JavaScript test runtime: verified_existing")
        return 0
    if not args.archive.exists() and args.download:
        # Download is explicit, bounded, and cannot replace an existing cache file.
        args.archive.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        with tempfile.TemporaryDirectory(prefix="node-download-", dir=args.archive.parent) as temporary:
            download = Path(temporary) / NODE_ARCHIVE
            started = time.monotonic()
            deadline = started + 120
            with urllib.request.urlopen(NODE_ARCHIVE_URL, timeout=30) as response, download.open("xb") as output:
                total = 0
                raw_sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ValueError("JavaScript runtime download exceeded its bound")
                    if raw_sock is not None and hasattr(raw_sock, "settimeout"):
                        try:
                            if not hasattr(raw_sock, "fileno") or raw_sock.fileno() >= 0:
                                raw_sock.settimeout(min(30.0, remaining))
                        except OSError:
                            pass
                    chunk = response.read(256 * 1024)
                    if time.monotonic() > deadline:
                        raise ValueError("JavaScript runtime download exceeded its bound")
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ARCHIVE_BYTES:
                        raise ValueError("JavaScript runtime download exceeded its bound")
                    output.write(chunk)
            print("JavaScript test runtime: " + install(download))
        return 0
    print("JavaScript test runtime: " + install(args.archive))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
