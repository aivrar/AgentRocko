"""Set identity only after the guardian verified and imported its prior image.

This fixed script is embedded in the guardian. It does not qualify an arbitrary
image: the caller must first verify the retained envelope and its rootfs digest.
"""

import os
import re
import stat
import sys
import tempfile
from pathlib import Path

target, build_id = Path(sys.argv[1]), sys.argv[2]
if re.fullmatch(r"build-[0-9a-f]{64}", build_id) is None:
    raise SystemExit("Recovery requires an exact image identity")
if not target.is_absolute() or any(path.is_symlink() for path in target.parents):
    raise SystemExit("Recovery identity path is unsafe")
expected = (build_id + "\n").encode("ascii")
if target.exists() or target.is_symlink():
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != len(expected):
        raise SystemExit("Recovery identity is unsafe")
    if target.read_bytes() != expected:
        raise SystemExit("Recovery identity belongs to another image")
else:
    descriptor, name = tempfile.mkstemp(prefix=".agent-rocko-recovery.", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(expected)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    if os.name == "posix":
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
