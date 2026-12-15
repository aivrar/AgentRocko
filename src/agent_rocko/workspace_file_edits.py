"""Compare-and-swap text edits confined to a conversation's owned copy."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat

from .harness_artifacts import _fsync_directory
from .workspace_commands import _binding, _execution, _read_execution
from .workspace_experiments import (
    MAX_WORKSPACE_FILE_BYTES,
    MAX_WORKSPACE_SNAPSHOT_BYTES,
    MAX_WORKSPACE_SNAPSHOT_FILES,
    MAX_WORKSPACE_SCAN_DIRECTORIES,
    MAX_WORKSPACE_SCAN_ENTRIES,
    WorkspaceExperimentCancellationError,
    WorkspaceExperimentConflict,
    _is_link_or_reparse,
    _stat_identity,
)
from .workspace_session_bindings import bound_workspace_root
from .workspace_materialization import IMAGE_SUFFIXES, MAX_EDIT_STAGING_BYTES, MAX_IMAGE_BYTES, image_kind

MAX_EDIT_BYTES = MAX_EDIT_STAGING_BYTES


def _path(root, relative):
    if (
        not isinstance(relative, str)
        or not relative
        or len(relative.encode()) > 4096
        or any(char in relative for char in ("\0", ":", "\r", "\n"))
    ):
        raise ValueError("Use a bounded path relative to the workspace copy")
    parts = relative.replace("\\", "/").split("/")
    if len(parts) > 32 or any(
        part in {"", "..", ".", ".git", ".recovery", "__pycache__"} for part in parts
    ):
        raise ValueError("Workspace path is outside the editable copy")
    current = root
    for index, part in enumerate(parts):
        current = current / part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            continue
        if _is_link_or_reparse(metadata):
            raise ValueError(
                "Workspace edit paths cannot contain links or reparse points"
            )
        if index < len(parts) - 1 and not stat.S_ISDIR(metadata.st_mode):
            raise ValueError("A parent in the workspace path is not a directory")
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError("Workspace path escaped its copy")
    return current, "/".join(parts)


def _read(path, image=False):
    limit = MAX_IMAGE_BYTES if image else MAX_EDIT_BYTES
    try:
        before = path.lstat()
    except FileNotFoundError:
        return {"exists": False, "sha256": None, "content": "", "size_bytes": 0,
                **({"data": None} if image else {})}, None
    if (
        _is_link_or_reparse(before)
        or not stat.S_ISREG(before.st_mode)
        or before.st_size > limit
    ):
        raise ValueError("Select a regular image file no larger than 8 MiB" if image
                         else "Select a regular UTF-8 text file no larger than 512 KiB")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or _stat_identity(opened)[:4] != _stat_identity(before)[:4]
        ):
            raise WorkspaceExperimentConflict("File changed before reading")
        raw = stream.read(limit + 1)
        if len(raw) > limit or _stat_identity(opened) != _stat_identity(
            os.fstat(stream.fileno())
        ):
            raise WorkspaceExperimentConflict("File changed while reading")
    if _stat_identity(before) != _stat_identity(path.lstat()):
        raise WorkspaceExperimentConflict("File changed while reading")
    return {
        "exists": True,
        "sha256": hashlib.sha256(raw).hexdigest(),
        **({"data": raw} if image else {"content": raw.decode("utf-8")}),
        "size_bytes": len(raw),
    }, before


def read_image(authority, fabric, experiment_id, relative, *, principal_id, cancel_check=None):
    """Step 4b: one image file of the copy as bytes ({"exists", "sha256", "data", "size_bytes"}). Any regular file of
    at most MAX_IMAGE_BYTES under an image name is read; whether it is an image is the writer's question."""
    if not isinstance(relative, str) or not relative.lower().endswith(IMAGE_SUFFIXES):
        raise ValueError("Only a .png, .jpg or .webp file is read as an image")
    binding = _binding(authority, fabric, experiment_id, principal_id)
    with _read_execution(fabric, experiment_id, cancel_check=cancel_check):
        root = bound_workspace_root(authority, binding)
        path, relative = _path(root, relative)
        value, _ = _read(path, image=True)
        return value


def _picture(path, relative):
    """planfix1: the plain record of a real picture (image_kind: its name and its own first bytes agree), for a text
    read: exists, sha256, size, kind, no text, the whole file as read (a review's check holds on its sha256). None when
    the file is absent or is not a real picture; the text read then answers as before."""
    value, _ = _read(path, image=True)
    data = value.pop("data", None)
    if not value["exists"] or not image_kind(relative, data):
        return None
    kind = {"png": "PNG", "jpg": "JPEG", "webp": "WebP"}[relative.rsplit(".", 1)[-1].lower()]
    return {**value, "kind": kind, "content": "", "total_lines": 0, "full_content": True,
            "picture": f"This file is a {kind} picture of {value['size_bytes']} bytes; it has no text to show. Its "
                       "sha256 is the file as it is now."}


def _page_arguments(start_line, line_count, find_text):
    """planfix1 fix round (2): the page and search checks a text read makes, for a picture's read."""
    if type(start_line) is not int or start_line < 1 or type(line_count) is not int or not 1 <= line_count <= 200:
        raise ValueError("Use a positive start line and 1–200 lines")
    if find_text is not None and (not isinstance(find_text, str) or not find_text or len(find_text.encode()) > 1024
                                  or any(char in find_text for char in ("\0", "\r", "\n"))):
        raise ValueError("find_text must be one nonempty literal line of at most 1024 UTF-8 bytes")


def _no_picture(current):
    """planfix1 fix round (1): a picture's read has no text; a text edit refuses it before any write."""
    if "picture" in current:
        raise ValueError(f"{current['path']} is a picture; a text edit can't change it")


def read_file(
    authority,
    fabric,
    experiment_id,
    relative,
    *,
    principal_id,
    start_line=None,
    line_count=None,
    find_text=None,
    cancel_check=None,
):
    binding = _binding(authority, fabric, experiment_id, principal_id)
    with _read_execution(fabric, experiment_id, cancel_check=cancel_check):
        root = bound_workspace_root(authority, binding)
        path, relative = _path(root, relative)
        picture = relative.lower().endswith(IMAGE_SUFFIXES)
        if picture:
            found = _picture(path, relative)
            if found is not None:
                if start_line is not None or line_count is not None or find_text is not None:
                    _page_arguments(start_line, line_count, find_text)  # Fix round (2): the same checks as text.
                    if find_text is not None:
                        found["search"] = {"find_text": find_text, "found": False, "matched_line": None,
                                           "next_start_line": None, "coverage": found["picture"]}
                return {"schema_version": 1, "experiment_id": experiment_id, "path": relative, **found}
        try:
            value, _ = _read(path)
        except UnicodeDecodeError:
            if not picture:
                raise
            raise ValueError(f"{relative} is named like a picture but is not a PNG, JPEG or WebP picture, and it is "
                             "not UTF-8 text either") from None
        value["full_content"] = True
        if start_line is not None or line_count is not None or find_text is not None:
            if (
                type(start_line) is not int
                or start_line < 1
                or type(line_count) is not int
                or not 1 <= line_count <= 200
            ):
                raise ValueError("Use a positive start line and 1–200 lines")
            # Match source/traceback lines; Unicode separators stay in the line.
            lines = re.findall(r'[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$', value["content"])
            found = None
            if find_text is not None:
                if (not isinstance(find_text, str) or not find_text
                        or len(find_text.encode()) > 1024
                        or any(char in find_text for char in ("\0", "\r", "\n"))):
                    raise ValueError("find_text must be one nonempty literal line of at most 1024 UTF-8 bytes")
                found = next((index + 1 for index in range(start_line - 1, len(lines))
                              if find_text in lines[index]), None)
                if found is not None:
                    start_line = found
                end_line = min(start_line - 1 + line_count, len(lines))
                value["search"] = {
                    "find_text": find_text, "found": found is not None, "matched_line": found,
                    "next_start_line": end_line + 1 if found is not None and end_line < len(lines) else None,
                    "coverage": "First case-sensitive literal line match at or after the requested start. "
                                "Returned source lines are exact; other occurrences may be in this page. "
                                "Continue after this page using next_start_line and the same file hash.",
                }
            selected = ("".join(lines[start_line - 1 : start_line - 1 + line_count])
                        if find_text is None or found is not None else "")
            if len(selected.encode()) > 32 * 1024:
                raise ValueError("Requested lines exceed 32 KiB; request fewer lines")
            value.update(
                content=selected,
                # Same rule as the baseline reader: a page that holds the whole
                # file is complete, so a worker may safely rewrite it whole.
                full_content=(start_line == 1 and line_count >= len(lines)
                              and (find_text is None or found is not None)),
                start_line=start_line,
                total_lines=len(lines),
            )
            shown_end = min(start_line - 1 + line_count, len(lines))
            if find_text is None and shown_end < len(lines):
                # revfix1: a page that stops before the file's end says so plainly, and how to read on.
                value["more"] = (f"Lines {start_line}-{shown_end} of {len(lines)} shown; "
                                 f"{len(lines) - shown_end} more lines follow. "
                                 f"Read on with start_line={shown_end + 1}.")
        return {
            "schema_version": 1,
            "experiment_id": experiment_id,
            "path": relative,
            **value,
        }


def append_text(
    authority,
    fabric,
    experiment_id,
    relative,
    *,
    principal_id,
    expected_sha256,
    content,
    cancel_check=None,
):
    """Append exact UTF-8 text without reconstructing any existing file bytes."""
    if (
        not isinstance(expected_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
        or not isinstance(content, str)
        or not content
        or len(content.encode()) > 32 * 1024
    ):
        raise ValueError("Supply the current SHA-256 and nonempty UTF-8 text of at most 32 KiB")
    current = read_file(
        authority, fabric, experiment_id, relative, principal_id=principal_id,
        cancel_check=cancel_check,
    )
    _no_picture(current)
    if not current["exists"]:
        raise WorkspaceExperimentConflict("File does not exist; use create_file for an absent file")
    if current["sha256"] != expected_sha256:
        raise WorkspaceExperimentConflict("File changed since reading; read its current SHA-256 again")
    return write_file(
        authority, fabric, experiment_id, relative,
        principal_id=principal_id, expected_sha256=expected_sha256,
        content=current["content"] + content, cancel_check=cancel_check,
    )


def replace_text(
    authority,
    fabric,
    experiment_id,
    relative,
    *,
    principal_id,
    expected_sha256,
    find,
    replacement,
    cancel_check=None,
):
    if (
        not isinstance(find, str)
        or not find
        or not isinstance(replacement, str)
        or len(find.encode()) > 64 * 1024
        or len(replacement.encode()) > 64 * 1024
    ):
        raise ValueError(
            "Use a nonempty unique search and a replacement of at most 64 KiB each"
        )
    current = read_file(
        authority, fabric, experiment_id, relative, principal_id=principal_id,
        cancel_check=cancel_check,
    )
    _no_picture(current)
    if current["sha256"] != expected_sha256:
        raise WorkspaceExperimentConflict(
            "File changed; inspect it before editing again"
        )
    matches = current["content"].count(find)
    if matches == 0:
        newline_hint = (
            " The file includes CRLF (\\r\\n); copying those lines as LF (\\n) will not match. If possible, choose a unique single-line search anchor from the latest file read, excluding its line ending. Typing literal backslash-r/backslash-n characters does not reproduce CRLF."
            if "\r\n" in current["content"] else ""
        )
        raise ValueError(
            "Search text must match exactly once; found no matches. "
            "Reread the exact span, including its literal newline characters." + newline_hint
        )
    if matches > 1:
        raise ValueError(
            f"Search text must match exactly once; found {matches} matches. "
            "Include more surrounding context."
        )
    offset = current["content"].index(find)
    updated = current["content"].replace(find, replacement, 1)
    saved = write_file(
        authority,
        fabric,
        experiment_id,
        relative,
        principal_id=principal_id,
        expected_sha256=expected_sha256,
        content=updated,
        cancel_check=cancel_check,
    )
    # Match the reader's CRLF/CR/LF source lines, including a match inside CRLF.
    line = 1
    for boundary in re.finditer(r"\r\n|\r|\n", updated):
        if boundary.end() > offset:
            break
        line += 1
    return {**saved, "read_back_hint": {
        "capability_id": "workspaces.read",
        "request": {"action": "experiment_file", "experiment_id": saved["experiment_id"],
                    "path": saved["path"], "start_line": line, "line_count": 1},
        "expected_file_sha256": saved["sha256"],
        "coverage": "One source line at the saved edit boundary; not complete-file verification. "
                    "Normal read permission and page-size limits still apply.",
    }}


def _capacity(root, cancel_check):
    """Metadata-only preflight; edits do not rehash every unrelated file."""
    directories = [root]
    total = files = entries = visited = 0
    while directories:
        current = directories.pop()
        visited += 1
        if visited > MAX_WORKSPACE_SCAN_DIRECTORIES:
            raise ValueError("Workspace directory limit exceeded")
        with os.scandir(current) as scan:
            for entry in scan:
                if cancel_check and cancel_check():
                    raise WorkspaceExperimentCancellationError(
                        "Workspace edit cancelled"
                    )
                entries += 1
                if entries > MAX_WORKSPACE_SCAN_ENTRIES:
                    raise ValueError("Workspace entry limit exceeded")
                metadata = entry.stat(follow_symlinks=False)
                if _is_link_or_reparse(metadata):
                    raise ValueError("Workspace copy contains a link or reparse point")
                if stat.S_ISDIR(metadata.st_mode):
                    directories.append(Path(entry.path))
                elif stat.S_ISREG(metadata.st_mode):
                    files += 1
                    total += metadata.st_size
                    if (
                        metadata.st_size > MAX_WORKSPACE_FILE_BYTES
                        or files > MAX_WORKSPACE_SNAPSHOT_FILES
                        or total > MAX_WORKSPACE_SNAPSHOT_BYTES
                    ):
                        raise ValueError("Workspace file or storage limit exceeded")
                else:
                    raise ValueError("Workspace copy contains a special file")
    return files, total, visited, entries


def write_file(
    authority,
    fabric,
    experiment_id,
    relative,
    *,
    principal_id,
    expected_sha256,
    content,
    cancel_check=None,
):
    if expected_sha256 is not None and (
        not isinstance(expected_sha256, str)
        or not re.fullmatch("[a-f0-9]{64}", expected_sha256)
    ):
        raise ValueError("Use the exact current file SHA, or null for a new file")
    if content is not None and (
        not isinstance(content, str) or len(content.encode("utf-8")) > MAX_EDIT_BYTES
    ):
        raise ValueError("Edited UTF-8 text exceeds 512 KiB")
    return _write(authority, fabric, experiment_id, relative, principal_id=principal_id,
                  expected_sha256=expected_sha256, raw=None if content is None else content.encode("utf-8"),
                  image=False, cancel_check=cancel_check)


def write_image(authority, fabric, experiment_id, relative, *, principal_id, expected_sha256, data,
                cancel_check=None, restore=False):
    """Step 4b: write_file for an image a job made: the same compare-and-swap, path rules and capacity, with bytes
    that must be the image their name says, at most MAX_IMAGE_BYTES. data=None removes the image.
    `restore` (a failed capture putting back the project's own earlier bytes): their kind is not checked, since they
    were the project's before; the size bound and the compare-and-swap still hold."""
    if expected_sha256 is not None and (
        not isinstance(expected_sha256, str)
        or not re.fullmatch("[a-f0-9]{64}", expected_sha256)
    ):
        raise ValueError("Use the exact current file SHA, or null for a new file")
    if not isinstance(relative, str) or not relative.lower().endswith(IMAGE_SUFFIXES):
        raise ValueError("Only a .png, .jpg or .webp file is written as an image")
    if data is not None and restore and (not isinstance(data, bytes) or len(data) > MAX_IMAGE_BYTES):
        raise ValueError("The bytes to put back are over 8 MiB")
    if data is not None and not restore and not image_kind(relative.lower(), data):
        raise ValueError("The bytes are not the PNG, JPEG or WebP image the name says, or are over 8 MiB")
    return _write(authority, fabric, experiment_id, relative, principal_id=principal_id,
                  expected_sha256=expected_sha256, raw=data, image=True, cancel_check=cancel_check)


def _write(authority, fabric, experiment_id, relative, *, principal_id, expected_sha256, raw, image, cancel_check):
    content = raw  # Only whether it is None is read below.
    binding = _binding(authority, fabric, experiment_id, principal_id, live=True)
    with _execution(fabric, experiment_id):
        root = bound_workspace_root(authority, binding)
        path, relative = _path(root, relative)
        image = image or (raw is None and relative.lower().endswith(IMAGE_SUFFIXES))
        current, metadata = _read(path, image)
        digest = None if raw is None else hashlib.sha256(raw).hexdigest()
        result = {
            "schema_version": 1,
            "experiment_id": experiment_id,
            "path": relative,
            "sha256": digest,
            "deleted": content is None,
            "source_modified": False,
        }
        if current["sha256"] == digest and (raw is None or current["exists"]):
            return {**result, "replayed": True}
        if current["sha256"] != expected_sha256:
            if not current["exists"]:
                raise WorkspaceExperimentConflict(
                    "File does not exist. Use create_file; look up its schema first if hidden. "
                    "For the generic experiment_file_write action, expected_sha256 must be null. "
                    "The SHA of an empty file is not an absent-file marker."
                )
            raise WorkspaceExperimentConflict(
                "File changed; inspect it before saving again"
            )
        files, total, dirs, entries = _capacity(root, cancel_check)
        missing = []
        parent = path.parent
        while parent != root and not parent.exists():
            missing.append(parent)
            parent = parent.parent
        extra = 0 if current["exists"] or raw is None else 1
        if (
            files + extra > MAX_WORKSPACE_SNAPSHOT_FILES
            or total - current["size_bytes"] + (len(raw) if raw is not None else 0)
            > MAX_WORKSPACE_SNAPSHOT_BYTES
            or dirs + len(missing) > MAX_WORKSPACE_SCAN_DIRECTORIES
            or entries + extra + len(missing) > MAX_WORKSPACE_SCAN_ENTRIES
        ):
            raise ValueError("Edit would exceed the managed workspace capacity")
        temporary = None
        created = []
        committed = False
        try:
            if raw is not None:
                # Outside executable files, inside the receipted experiment.
                # The experiment's OS execution lease excludes another writer.
                # A crash retains at most one unpublished edit, included in the
                # owner's existing reviewed cleanup rather than an orphan file.
                staging = root.parent / '.workspace-edit.pending'
                try:
                    previous = staging.lstat()
                except FileNotFoundError:
                    previous = None
                if previous is not None:
                    if (_is_link_or_reparse(previous) or not stat.S_ISREG(previous.st_mode)
                            or previous.st_size > max(MAX_EDIT_BYTES, MAX_IMAGE_BYTES)):
                        raise WorkspaceExperimentConflict('Workspace edit staging requires owner review')
                    staging.unlink()
                descriptor = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
                temporary = staging
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                temporary.chmod(
                    0o600
                    if metadata is None
                    else stat.S_IMODE(metadata.st_mode) & 0o777
                )
            if cancel_check and cancel_check():
                raise WorkspaceExperimentCancellationError("Workspace edit cancelled")
            latest, _ = _read(_path(root, relative)[0], image)
            if latest["sha256"] != expected_sha256:
                raise WorkspaceExperimentConflict(
                    "File changed during edit preparation"
                )
            if raw is None:
                path.unlink()
            else:
                for directory in reversed(missing):
                    directory.mkdir(mode=0o700)
                    created.append(directory)
                _path(root, relative)
                os.replace(temporary, path)
                temporary = None
            committed = True
            _fsync_directory(path.parent)
            for directory in created:
                _fsync_directory(directory.parent)
            return {**result, "replayed": False}
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            if not committed:
                for directory in reversed(created):
                    if directory.resolve().is_relative_to(root.resolve()):
                        try:
                            directory.rmdir()
                        except OSError:
                            pass
