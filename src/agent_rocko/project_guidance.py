"""Source221 (B5): a user project's own instructions for the agents working in its copy.

The host reads the copy's top-level AGENTS.md (or CLAUDE.md when there is none), bounded, and the workflow prompt
gives it to the worker and the reviewer as project guidance: how the project is built, styled and tested, including
its own test command. It never widens a grant, limit or scope. AR's own self-build never sees it, because a
self-build session is never bound to a copy (workspace_session_bindings.py:245-256).
"""
import errno
import hashlib
import os
import stat

GUIDANCE_FILES = ("AGENTS.md", "CLAUDE.md")
MAX_GUIDANCE_BYTES = 16 * 1024
GUIDANCE_FIELDS = frozenset({"path", "sha256", "size_bytes", "text", "truncated"})


def read_project_guidance(fabric, capsule_id):
    """The copy's guidance as {path, sha256, size_bytes, text, truncated}, or None (no bound copy, or no file).

    Only a regular file at the copy's top level counts; a link is never followed and a directory or pipe is skipped.
    sha256 is of the text given, which is cut on a line end at MAX_GUIDANCE_BYTES when the file is larger.
    """
    from .workspace_session_bindings import _capsule_workspace
    root, binding = _capsule_workspace(fabric, capsule_id)
    if binding is None:
        return None
    for name in GUIDANCE_FILES:
        try:
            descriptor = os.open(root / name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        except FileNotFoundError:
            continue
        except OSError as exc:
            if exc.errno == errno.ELOOP:  # A link: never followed out of the copy.
                continue
            raise
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                continue
            data = b""
            while len(data) <= MAX_GUIDANCE_BYTES:
                part = os.read(descriptor, MAX_GUIDANCE_BYTES + 1 - len(data))
                if not part:
                    break
                data += part
        finally:
            os.close(descriptor)
        truncated = len(data) > MAX_GUIDANCE_BYTES
        if truncated:
            data = data[:MAX_GUIDANCE_BYTES]
            end = data.rfind(b"\n")
            data = data[:end + 1] if end >= 0 else data
        text = data.decode("utf-8", errors="replace")
        return {"path": name, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "size_bytes": info.st_size,
                "text": text, "truncated": truncated}
    return None
