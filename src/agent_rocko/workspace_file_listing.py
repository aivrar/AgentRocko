"""Bounded current-copy discovery without reading or hashing file contents."""
from __future__ import annotations

import json
import os
import stat

from .workspace_commands import _binding, _read_execution
from .workspace_file_edits import _path
from .workspace_experiments import (
    MAX_WORKSPACE_SCAN_DIRECTORIES,
    MAX_WORKSPACE_SCAN_ENTRIES,
    MAX_WORKSPACE_SNAPSHOT_FILES,
    WorkspaceExperimentCancellationError,
    WorkspaceExperimentConflict,
    _EXCLUDED_DIRECTORY_NAMES,
    _is_link_or_reparse,
    _stat_identity,
)
from .workspace_session_bindings import bound_workspace_root

MAX_LIST_PAGE = 50
MAX_LIST_BYTES = 32 * 1024


def list_files(authority, fabric, experiment_id, *, principal_id,
               directory="", after_path=None, limit=25, cancel_check=None):
    binding = _binding(authority, fabric, experiment_id, principal_id)
    if not isinstance(directory, str) or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE:
        raise ValueError("Use a copy-relative directory (empty for root) and a limit of 1-50")

    def cancelled():
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError("Workspace file listing cancelled")

    with _read_execution(fabric, experiment_id, cancel_check=cancel_check):
        cancelled()
        root = bound_workspace_root(authority, binding)
        # Directory syntax may end in one separator. Keep the shared read/edit
        # validator strict, including empty/absolute and repeated separators.
        if (1 < len(directory.encode()) <= 4096
                and directory.endswith(("/", "\\"))):
            directory = directory[:-1]
        target, directory = _path(root, directory) if directory else (root, "")
        try:
            target.lstat()
        except FileNotFoundError:
            raise KeyError("Workspace listing directory was not found") from None
        if after_path is not None:
            _, after_path = _path(root, after_path)
            if directory and not after_path.startswith(directory + "/"):
                raise ValueError("after_path must belong to the requested directory")
        pending = [target]
        files = []
        directory_count = entry_count = 0
        while pending:
            cancelled()
            folder = pending.pop()
            if folder != root:
                _path(root, folder.relative_to(root).as_posix())
            before = folder.lstat()
            if _is_link_or_reparse(before) or not stat.S_ISDIR(before.st_mode):
                raise ValueError("Select a regular workspace directory without links or reparse points")
            directory_count += 1
            if directory_count > MAX_WORKSPACE_SCAN_DIRECTORIES:
                raise ValueError("File listing exceeds the directory scan bound; select a narrower directory")
            with os.scandir(folder) as entries:
                for entry in entries:
                    cancelled()
                    entry_count += 1
                    if entry_count > MAX_WORKSPACE_SCAN_ENTRIES:
                        raise ValueError("File listing exceeds the entry scan bound; select a narrower directory")
                    metadata = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(metadata.st_mode) and entry.name in _EXCLUDED_DIRECTORY_NAMES:
                        continue
                    if _is_link_or_reparse(metadata):
                        raise ValueError("Workspace listing cannot follow links or reparse points")
                    path = folder / entry.name
                    relative = path.relative_to(root).as_posix()
                    _path(root, relative)
                    if stat.S_ISDIR(metadata.st_mode):
                        pending.append(path)
                    elif stat.S_ISREG(metadata.st_mode):
                        files.append({"path": relative, "size_bytes": metadata.st_size})
                        if len(files) > MAX_WORKSPACE_SNAPSHOT_FILES:
                            raise ValueError("File listing exceeds the file bound; select a narrower directory")
                    else:
                        raise ValueError("Workspace listing contains a special entry")
            if _stat_identity(before) != _stat_identity(folder.lstat()):
                raise WorkspaceExperimentConflict("Directory changed during listing; retry the page")
        cancelled()
        files.sort(key=lambda row: row["path"])
        remaining = [row for row in files if after_path is None or row["path"] > after_path]
        page = remaining[:limit]
        while True:
            more = len(remaining) > len(page)
            result = {"schema_version": 1, "experiment_id": experiment_id,
                      "directory": directory, "coverage": "current_copy_regular_files",
                      "files": page, "has_more": more,
                      "next_after_path": page[-1]["path"] if more and page else None,
                      "content_hashed": False,
                      "excluded_directory_names": sorted(_EXCLUDED_DIRECTORY_NAMES)}
            if len(json.dumps(result, ensure_ascii=True, separators=(",", ":")).encode()) <= MAX_LIST_BYTES:
                return result
            if len(page) <= 1:
                raise ValueError("File path metadata exceeds the bounded listing response")
            page = page[:-1]
