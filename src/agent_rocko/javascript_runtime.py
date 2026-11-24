"""Pinned JavaScript interpreter for tests inside the existing Linux sandbox.

This is not a shell or a package manager. Callers still execute their tests under
the host-owned qualification sandbox and its resource/deadline limits.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat

NODE_VERSION = "v24.21.0"
NODE_ARCHIVE = f"node-{NODE_VERSION}-linux-x64.tar.xz"
NODE_ARCHIVE_URL = f"https://nodejs.org/dist/{NODE_VERSION}/{NODE_ARCHIVE}"
NODE_ARCHIVE_SHA256 = "fd8e59d5a511510f6a298afb548f18c7d2b1be404d8b4a27d94fbe49f56cb2d6"
NODE_ROOT = Path("/usr/local/lib/agent-rocko/javascript") / NODE_VERSION
NODE_FILES = {
    "node": (126595440, "7fde7b8afa198da66257f42ee2001d874c7355631e6d1579a5fb5ef1f246df4c"),
    "LICENSE": (157609, "5888dbb9a1d2b18f2c3e6c5f6af1b39de658372b402a0577b002777f14c62ace"),
}


def verify_javascript_runtime(root: Path = NODE_ROOT) -> Path:
    """Verify immutable interpreter bytes on use; never trust a cached verdict."""
    root = Path(root)
    if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError("JavaScript runtime directory is missing or unsafe")
    for name, (size, expected) in NODE_FILES.items():
        path = root / name
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1
                    or metadata.st_size != size or metadata.st_mode & 0o022):
                raise ValueError("JavaScript runtime file metadata differs from its lock")
            digest = hashlib.sha256()
            remaining = size
            while remaining:
                chunk = stream.read(min(256 * 1024, remaining))
                if not chunk:
                    raise ValueError("JavaScript runtime file was truncated")
                digest.update(chunk)
                remaining -= len(chunk)
            if stream.read(1) or digest.hexdigest() != expected:
                raise ValueError("JavaScript runtime checksum differs from its lock")
            if name == "node" and not metadata.st_mode & stat.S_IXUSR:
                raise ValueError("JavaScript runtime is not executable")
    return root / "node"


def javascript_test_command() -> list[str]:
    """Return a verified interpreter with bounded heap and no JIT reservation.

    The caller may append Node arguments and pass source on stdin. Disabling JIT
    avoids V8's large executable-address reservation under the existing 1GiB
    RLIMIT_AS. Physical memory, processes and CPU remain bounded by the cgroup.
    """
    return [str(verify_javascript_runtime()), "--jitless", "--max-old-space-size=32"]
