"""Restore verified selected-file checkpoints into portable owned directories."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile

from .bounded_json import BoundedJsonError, read_bounded_json
from .harness_artifacts import _fsync_directory
from .workspace_experiments import (
    MAX_WORKSPACE_FILE_BYTES,
    MAX_WORKSPACE_MANIFEST_BYTES,
    MAX_WORKSPACE_SNAPSHOT_BYTES,
    MAX_WORKSPACE_SNAPSHOT_FILES,
    WorkspaceExperimentCancellationError,
    WorkspaceExperimentConflict,
    WorkspaceExperimentIntegrityError,
    _canonical_bytes,
    _identifier,
    _is_link_or_reparse,
    _stat_identity,
    _AGENT_SKIPPED_DIRECTORY_NAMES,
    _EXCLUDED_DIRECTORY_NAMES,
    _looks_secret,
    MAX_WORKSPACE_SCAN_DIRECTORIES,
    MAX_WORKSPACE_SCAN_ENTRIES,
)

MAX_EXPERIMENTS = 256


def _directory(path):
    metadata = path.lstat()
    if _is_link_or_reparse(metadata) or not stat.S_ISDIR(metadata.st_mode):
        raise WorkspaceExperimentIntegrityError(
            "Experiment directory is not a real directory"
        )
    return path


MAX_EDIT_STAGING_BYTES = 512 * 1024
# Road line 4 (step 4b): an image a CLI job made with AR's image tool goes into the project copy and back to the
# person's repo as bytes, only under these names and only when its bytes are that kind of image (never merged; the
# text patch still leaves it out). The same bound as the job's tool (job_tool_server.JOB_IMAGE_MAX_BYTES).
MAX_IMAGE_BYTES = 8 * 1024 * 1024
IMAGE_SUFFIXES = (".png", ".jpg", ".webp")


def image_kind(relative, data):
    """Step 4b: whether `data` is the image its name says (PNG, JPEG or WebP by its own first bytes), within
    MAX_IMAGE_BYTES."""
    suffix = relative.rsplit(".", 1)[-1].lower() if isinstance(relative, str) and "." in relative else ""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_IMAGE_BYTES:
        return False
    return ((suffix == "png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
            or (suffix == "jpg" and data.startswith(b"\xff\xd8\xff"))
            or (suffix == "webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


def _root(authority):
    parent = _directory(authority.database_path.parent)
    root = parent / "experiments"
    if root.resolve().is_relative_to(authority.workspace_root):
        raise ValueError("Experiment storage must be outside the source workspace")
    root.mkdir(exist_ok=True)
    _directory(root)
    return root


def _token(experiment_id):
    return (
        "branch-"
        + hashlib.sha256(
            _identifier(experiment_id, "experiment_id").encode()
        ).hexdigest()
    )


def _read_receipt_file(path, target_name):
    metadata = path.lstat()
    if _is_link_or_reparse(metadata) or not stat.S_ISREG(metadata.st_mode):
        raise WorkspaceExperimentIntegrityError("Experiment receipt is not a regular file")
    receipt = read_bounded_json(
        path, max_bytes=MAX_WORKSPACE_MANIFEST_BYTES
    )
    if not isinstance(receipt, dict):
        raise WorkspaceExperimentIntegrityError("Experiment receipt must be an object")
    expected = receipt.get("receipt_sha256")
    body = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    if hashlib.sha256(_canonical_bytes(body)).hexdigest() != expected:
        raise WorkspaceExperimentIntegrityError("Experiment receipt hash differs")
    if receipt.get("schema_version") != 1 or _token(
        receipt["experiment_id"]
    ) != target_name.removesuffix(".pending"):
        raise WorkspaceExperimentIntegrityError("Experiment receipt identity differs")
    return receipt


def _receipt(path):
    _directory(path)
    return _read_receipt_file(path / "receipt.json", path.name)


def _cleanup_marker(target):
    return target.with_name("." + target.name + ".cleanup-receipt")


def _cleanup_receipt(target):
    """A renamed exact receipt owns only an empty or already removed directory."""
    marker = _cleanup_marker(target)
    if not marker.exists() and not marker.is_symlink():
        return _receipt(target), None
    receipt = _read_receipt_file(marker, target.name)
    if target.exists() or target.is_symlink():
        _directory(target)
        with os.scandir(target) as entries:
            if next(entries, None) is not None:
                raise WorkspaceExperimentConflict("Cleanup completion directory is no longer empty")
    return receipt, marker


def read_experiment(authority, experiment_id):
    root = _root(authority)
    folder = root / _token(experiment_id)
    marker = _cleanup_marker(folder)
    if marker.exists() or marker.is_symlink():
        raise WorkspaceExperimentConflict("Experiment removal is pending; inspect cleanup again")
    if not folder.exists():
        raise KeyError("Workspace experiment was not found")
    result = _receipt(folder)
    _directory(folder / "files")
    return result


def experiment_root(authority, experiment_id):
    """Internal path resolution only; public responses retain portable identities."""
    read_experiment(authority, experiment_id)
    return _root(authority) / _token(experiment_id) / "files"


def list_experiments(authority):
    root = _root(authority)
    rows = {}
    pending = {}
    with os.scandir(root) as entries:
        for index, entry in enumerate(entries):
            if index >= MAX_EXPERIMENTS * 4:
                raise WorkspaceExperimentConflict(
                    "Experiment directory exceeds its bound"
                )
            if entry.name.startswith(".branch-") and entry.name.endswith(".cleanup-receipt"):
                name = entry.name[1:-len(".cleanup-receipt")]
                receipt, _ = _cleanup_receipt(root / name)
                (pending if name.endswith(".pending") else rows)[name] = receipt
                continue
            if not entry.name.startswith("branch-"):
                continue
            marker = _cleanup_marker(Path(entry.path))
            if marker.exists() or marker.is_symlink():
                # The separately validated marker is the sole finalization row.
                continue
            if entry.name.endswith(".pending"):
                try:
                    pending[entry.name] = _receipt(Path(entry.path))
                except (FileNotFoundError, BoundedJsonError, ValueError, KeyError,
                        WorkspaceExperimentIntegrityError):
                    # No valid ownership receipt: preserve for an offline review.
                    continue
            else:
                rows[entry.name] = _receipt(Path(entry.path))
    if len(rows) > MAX_EXPERIMENTS or len(pending) > MAX_EXPERIMENTS * 2:
        raise WorkspaceExperimentConflict("Experiment directory exceeds its bound")
    return {
        "experiments": sorted(
            rows.values(), key=lambda r: (r["created_at_ns"], r["experiment_id"])
        ),
        "limit": MAX_EXPERIMENTS,
        "pending_experiments": sorted(pending.values(), key=lambda r: r["experiment_id"]),
    }


def materialize_checkpoint(
    authority, checkpoint_id, *, experiment_id, created_by, cancel_check=None
):
    """Exact retries recover publication; files are copied once, never hardlinked."""
    actor = _identifier(created_by, "created_by")
    actor = "user" if actor.startswith("first-party-ui:") else actor
    token = _token(experiment_id)
    checkpoint = authority.get_snapshot(checkpoint_id)
    if checkpoint["snapshot_kind"] != "checkpoint" or not checkpoint.get(
        "content_restorable"
    ):
        raise ValueError("Select a restorable workspace checkpoint")
    files = checkpoint["files"]
    if not 0 <= len(files) <= MAX_WORKSPACE_SNAPSHOT_FILES:
        raise ValueError("Checkpoint file count exceeds the experiment bound")
    if not files and (checkpoint.get("selected_paths") != []
                      or checkpoint.get("file_count") != 0 or checkpoint.get("total_bytes") != 0):
        raise ValueError("An empty project baseline must contain no selected source paths or bytes")
    paths = set()
    total = 0
    for row in files:
        path = row["path"]
        parts = PurePosixPath(path).parts
        if (
            not parts
            or PurePosixPath(path).is_absolute()
            or PurePosixPath(path).as_posix() != path
            or any(part in {".", ".."} or ":" in part or "\\" in part for part in parts)
            or path.casefold() in paths
        ):
            raise ValueError(
                "Checkpoint paths are not distinct portable relative files"
            )
        paths.add(path.casefold())
        size = row["size_bytes"]
        if type(size) is not int or not 0 <= size <= MAX_WORKSPACE_FILE_BYTES:
            raise ValueError("Checkpoint file exceeds the experiment byte bound")
        total += size
    if total != checkpoint["total_bytes"] or total > MAX_WORKSPACE_SNAPSHOT_BYTES:
        raise ValueError("Checkpoint total exceeds the experiment byte bound")
    root = _root(authority)
    target, pending = root / token, root / (token + ".pending")
    _make_room(authority, target, cancel_check)
    # The existing bounded SQLite write lock serializes publication across hosts.
    # Reads of snapshots do not run scans or wait on a separate process service.
    connection = authority._connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        if any(_cleanup_marker(path).exists() or _cleanup_marker(path).is_symlink()
               for path in (target, pending)):
            raise WorkspaceExperimentConflict("Experiment removal is pending; inspect cleanup again")
        expected = {
            "schema_version": 1,
            "experiment_id": experiment_id,
            "checkpoint_id": checkpoint_id,
            "checkpoint_sha256": checkpoint["snapshot_sha256"],
            "created_by": actor,
            "file_count": len(files),
            "total_bytes": total,
            "selected_paths": checkpoint["selected_paths"],
            "source_workspace_id": checkpoint["workspace_id"],
            "execution_started": False,
            "source_modified": False,
            "file_modes": "owner_read_write_preserve_execute",
        }
        if target.exists() or target.is_symlink():
            receipt = read_experiment(authority, experiment_id)
            if any(receipt.get(k) != v for k, v in expected.items()):
                raise WorkspaceExperimentConflict(
                    "Experiment ID already belongs to another checkpoint or owner"
                )
            return {**receipt, "created": False}
        if pending.exists() or pending.is_symlink():
            _directory(pending)
            try:
                receipt = _receipt(pending)
            except (
                FileNotFoundError,
                BoundedJsonError,
                json.JSONDecodeError,
                UnicodeError,
            ):
                # A crash before the small receipt was fully written leaves an
                # unpublished temporary copy. The DB lock excludes a live copier.
                receipt = None
            if receipt is not None and any(
                receipt.get(k) != v for k, v in expected.items()
            ):
                raise WorkspaceExperimentConflict(
                    "Interrupted experiment belongs to another request"
                )
            _remove_pending(root, pending)
        if len(list_experiments(authority)["experiments"]) >= MAX_EXPERIMENTS:
            raise WorkspaceExperimentConflict(
                "Experiment limit reached; retain or remove an existing experiment first"
            )
        expected["created_at_ns"] = max(int(authority.clock_ns()), 1)
        expected["receipt_sha256"] = hashlib.sha256(
            _canonical_bytes(expected)
        ).hexdigest()
        destination = pending / "files"
        pending.mkdir(mode=0o700)
        try:
            with (pending / "receipt.json").open("xb") as stream:
                stream.write(
                    _canonical_bytes(expected, maximum=MAX_WORKSPACE_MANIFEST_BYTES)
                )
                stream.flush()
                os.fsync(stream.fileno())
            destination.mkdir(mode=0o700)
            directories = {destination, pending}
            for row in files:
                if cancel_check is not None and cancel_check():
                    raise WorkspaceExperimentCancellationError(
                        "Experiment restoration cancelled"
                    )
                path = destination / row["path"]
                path.parent.mkdir(parents=True, exist_ok=True)
                directories.update(
                    parent
                    for parent in path.parents
                    if parent == pending or parent.is_relative_to(pending)
                )
                digest = hashlib.sha256()
                written = 0
                with path.open("xb") as output:
                    if row["size_bytes"]:
                        artifact = authority.artifact_store.verify(
                            row["artifact_id"], cancel_check=cancel_check
                        )
                        if (
                            artifact.sha256 != row["sha256"]
                            or artifact.size_bytes != row["size_bytes"]
                        ):
                            raise WorkspaceExperimentIntegrityError(
                                "Checkpoint artifact identity differs"
                            )
                        for chunk in authority.artifact_store.iter_verified_range(
                            artifact, cancel_check=cancel_check
                        ):
                            written += len(chunk)
                            if written > row["size_bytes"]:
                                raise WorkspaceExperimentIntegrityError(
                                    "Checkpoint artifact grew while restoring"
                                )
                            digest.update(chunk)
                            output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                if written != row["size_bytes"] or digest.hexdigest() != row["sha256"]:
                    raise WorkspaceExperimentIntegrityError(
                        "Restored checkpoint file differs"
                    )
                # A private editable copy; do not carry special bits or deny its
                # owner the ability to clean up a cancelled Windows restoration.
                path.chmod(0o600 | (row["mode"] & 0o111))
            if cancel_check is not None and cancel_check():
                raise WorkspaceExperimentCancellationError(
                    "Experiment restoration cancelled"
                )
            for directory in sorted(
                directories, key=lambda p: len(p.parts), reverse=True
            ):
                _fsync_directory(directory)
            pending.rename(target)
            _fsync_directory(root)
        except BaseException:
            if pending.exists():
                _remove_pending(root, pending)
            raise
        return {**expected, "created": True}
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        connection.close()


def _remove_pending(root, pending):
    _directory(root)
    _directory(pending)
    resolved = pending.resolve(strict=True)
    if resolved.parent != root.resolve(strict=True) or not pending.name.endswith(
        ".pending"
    ):
        raise WorkspaceExperimentIntegrityError(
            "Refusing cleanup outside the owned experiment staging directory"
        )
    shutil.rmtree(resolved)


def _fetch_run_history_metadata(connection, experiment_id):
    """W19.5 review P2-5: fetch bounded run history and shared-log ownership in SQLite without holding a cursor
    across filesystem lstat() calls."""
    from .workspace_commands import MAX_RETAINED_RUNS, _record_sha
    rows = connection.execute(
        'SELECT * FROM workspace_command_runs WHERE experiment_id=? ORDER BY run_id LIMIT ?',
        (experiment_id, MAX_RETAINED_RUNS + 1),
    ).fetchall()
    if len(rows) > MAX_RETAINED_RUNS:
        raise WorkspaceExperimentConflict('Retained test history exceeds its cleanup bound')
    entries = [
        {'run_id': row['run_id'], 'record_sha256': _record_sha(row), 'log_name': row['log_name']}
        for row in rows
    ]
    shared_logs = set()
    for name in dict.fromkeys(item['log_name'] for item in entries if item['log_name'] is not None):
        if connection.execute(
            'SELECT 1 FROM workspace_command_runs WHERE log_name=? AND experiment_id<>? LIMIT 1',
            (name, experiment_id),
        ).fetchone() is not None:
            shared_logs.add(name)
    return entries, shared_logs


def _inspect_run_history_files(entries, shared_logs, native_runner, cancel_check):
    """Inspect owned log files on disk after all SQLite queries/cursors are finished."""
    records, logs, log_bytes = [], {}, 0
    for item in entries:
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError('Experiment cleanup cancelled')
        name = item['log_name']
        records.append(item)
        if name is None or name in logs:
            continue
        if native_runner is None or not name or Path(name).name != name:
            raise WorkspaceExperimentConflict('Run log ownership is unavailable')
        root = _directory(native_runner.log_root)
        path = root / name
        if path.resolve().parent != root.resolve():
            raise WorkspaceExperimentIntegrityError('Run log is outside its owned directory')
        if name in shared_logs:
            raise WorkspaceExperimentConflict('Run log is also retained by another copy')
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            identity = None  # An interrupted earlier cleanup may have removed it.
        else:
            if _is_link_or_reparse(metadata) or not stat.S_ISREG(metadata.st_mode):
                raise WorkspaceExperimentIntegrityError('Run log is not a regular owned file')
            identity = list(map(str, _stat_identity(metadata)))
            log_bytes += metadata.st_size
        logs[name] = {'path': path, 'identity': identity}
    return records, logs, log_bytes


def _review_run_history(connection, experiment_id, native_runner, cancel_check):
    """Bind reviewed deletion to this copy's bounded records and owned log files."""
    entries, shared_logs = _fetch_run_history_metadata(connection, experiment_id)
    return _inspect_run_history_files(entries, shared_logs, native_runner, cancel_check)


def _cleanup_review(authority, connection, experiment_id, pending, cancel_check, native_runner):
    if type(pending) is not bool:
        raise ValueError("pending must be a boolean")
    if cancel_check is not None and cancel_check():
        raise WorkspaceExperimentCancellationError("Experiment cleanup cancelled")
    # W19.5 review P2-5: fetch ownership and run-history metadata first in one short read transaction (closing it
    # before any filesystem scandir/lstat when called outside a writer's BEGIN IMMEDIATE) so slow log/workspace
    # disks never hold a SQLite SHARED lock or live cursor across writer commits.
    started_read_tx = False
    if not connection.in_transaction:
        connection.execute("BEGIN DEFERRED")
        started_read_tx = True
    try:
        owner = connection.execute(
            'SELECT b.capsule_id FROM workspace_session_bindings b '
            'LEFT JOIN workspace_session_releases r ON r.capsule_id=b.capsule_id '
            'WHERE b.experiment_id=? AND r.capsule_id IS NULL',
            (experiment_id,)).fetchone()
        owner_capsule_id = owner['capsule_id'] if owner is not None else None
        history_entries, shared_logs = ([], set()) if pending else _fetch_run_history_metadata(
            connection, experiment_id
        )
    finally:
        if started_read_tx and connection.in_transaction:
            connection.execute("ROLLBACK")
    root = _root(authority)
    target = root / (_token(experiment_id) + (".pending" if pending else ""))
    receipt, marker = _cleanup_receipt(target)
    if owner_capsule_id is not None:
        raise WorkspaceExperimentConflict(
            f"Experiment is retained by session {owner_capsule_id}; its workspace owner must release it first")
    if receipt.get("execution_started") is not False:
        raise WorkspaceExperimentConflict("An executed experiment requires its execution owner to release it")
    if target.resolve().parent != root.resolve(strict=True):
        raise WorkspaceExperimentIntegrityError("Experiment is outside its owned root")
    # Include all entries, including changed/added files and empty directories.
    # A size/identity review does not need to read every file's contents.
    present = target.exists()
    rows, directories = [], [target] if present else []
    total = file_count = directory_count = 0
    marker_identity = None
    if marker is not None:
        metadata = marker.lstat()
        marker_identity = list(map(str, _stat_identity(metadata)))
        total, file_count = metadata.st_size, 1
    while directories:
        folder = directories.pop()
        directory_count += 1
        if directory_count > MAX_WORKSPACE_SCAN_DIRECTORIES:
            raise ValueError("Experiment cleanup exceeds its directory bound")
        before = _directory(folder).lstat()
        with os.scandir(folder) as entries:
            for entry in entries:
                if cancel_check is not None and cancel_check():
                    raise WorkspaceExperimentCancellationError("Experiment cleanup cancelled")
                if len(rows) >= MAX_WORKSPACE_SCAN_ENTRIES:
                    raise ValueError("Experiment cleanup exceeds its entry bound")
                path = folder / entry.name
                metadata = path.lstat()
                if _is_link_or_reparse(metadata):
                    raise WorkspaceExperimentIntegrityError("Experiment cleanup contains a link or reparse point")
                if stat.S_ISDIR(metadata.st_mode):
                    directories.append(path)
                elif stat.S_ISREG(metadata.st_mode):
                    file_count += 1
                    total += metadata.st_size
                    # Beside the project's own files: receipt.json, changes.patch, .workspace-edit.pending and one
                    # temporary file an interrupted patch or write-back left.
                    if (file_count > MAX_WORKSPACE_SNAPSHOT_FILES + 4
                            or total > MAX_WORKSPACE_SNAPSHOT_BYTES + MAX_WORKSPACE_MANIFEST_BYTES + MAX_PATCH_BYTES
                            + max(MAX_EDIT_STAGING_BYTES, MAX_IMAGE_BYTES)):
                        raise ValueError("Experiment cleanup exceeds its file or byte bound")
                else:
                    raise WorkspaceExperimentIntegrityError("Experiment cleanup contains a special entry")
                rows.append([path.relative_to(target).as_posix(), list(map(str, _stat_identity(metadata)))])
        if _stat_identity(folder.lstat()) != _stat_identity(before):
            raise WorkspaceExperimentConflict("Experiment changed during cleanup review")
    # A staging directory is not the final copy and never owns its run history.
    records, logs, log_bytes = ([], {}, 0) if pending else _inspect_run_history_files(
        history_entries, shared_logs, native_runner, cancel_check)
    result = {"schema_version": 1, "experiment_id": experiment_id, "pending": pending,
              "receipt_sha256": receipt["receipt_sha256"], "file_count": file_count,
              "reclaimable_bytes": total + log_bytes, "test_run_count": len(records),
              "test_log_bytes": log_bytes, "checkpoint_preserved": True, "mutates": False}
    result["review_sha256"] = hashlib.sha256(_canonical_bytes({
        "review": result, "entries": sorted(rows),
        "root_identity": list(map(str, _stat_identity(target.lstat()))) if present else None,
        "cleanup_marker_identity": marker_identity,
        "test_records": records, "test_logs": {name: value['identity'] for name, value in logs.items()},
    })).hexdigest()
    return target, result, logs, marker


# Source185: a project's changes as one patch file beside its copy; experiment cleanup removes it with the copy.
PATCH_FILE = "changes.patch"
MAX_PATCH_BYTES = 8 * 1024 * 1024
_QUOTED_NAME_CHARACTERS = frozenset('\t\n\r"\\')  # Names git would quote; left out rather than mis-parsed.


def _patch_lines(data):
    """UTF-8 text split on "\\n" only, or None for binary. str.splitlines also splits on form feeds and the like."""
    if data is None:
        return []
    if b"\0" in data:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    parts = text.split("\n")
    return [part + "\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def _file_patch(path, old, new, mode):
    import difflib
    before, after = _patch_lines(old), _patch_lines(new)
    if before is None or after is None:
        return None
    lines = [f"diff --git a/{path} b/{path}\n"]
    if old is None:
        lines.append(f"new file mode {mode}\n")
    elif new is None:
        lines.append("deleted file mode 100644\n")
    for index, line in enumerate(difflib.unified_diff(before, after, "/dev/null" if old is None else "a/" + path,
                                                      "/dev/null" if new is None else "b/" + path, n=3)):
        if index < 2 and " " in path and not line.endswith("/dev/null\n"):
            line = line[:-1] + "\t\n"  # As git writes it: a tab ends a name with a space, for patch -p1.
        lines.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(lines)


def _checkpoint_bytes(authority, row, cancel_check):
    if not row["size_bytes"]:
        return b""
    artifact = authority.artifact_store.verify(row["artifact_id"], cancel_check=cancel_check)
    if artifact.sha256 != row["sha256"] or artifact.size_bytes != row["size_bytes"]:
        raise WorkspaceExperimentIntegrityError("Checkpoint artifact identity differs")
    return b"".join(authority.artifact_store.iter_verified_range(artifact, cancel_check=cancel_check))


def _host_path(path):
    """The path as Windows shows it (\\\\wsl.localhost\\...) when running in WSL; otherwise the path itself."""
    if shutil.which("wslpath"):
        try:
            done = subprocess.run(["wslpath", "-w", str(path)], stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=5, check=False)
            if done.returncode == 0 and done.stdout.strip():
                return done.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return str(path)


def _project_changes(authority, experiment_id, cancel_check, images=False):
    """The copy's changed files since its starting checkpoint, with what was left out and why (Source185's rules).
    Source192: shared by the patch and the git write-back, so both hold exactly the same files.
    Step 4b: `images` (the write-back): a changed .png, .jpg or .webp whose new bytes are that image (or a removed
    one) is carried as bytes, marked "image"; the text patch (images False) still leaves it out."""
    receipt = read_experiment(authority, experiment_id)
    checkpoint = authority.get_snapshot(receipt["checkpoint_id"])
    files_root = experiment_root(authority, experiment_id)
    base = {row["path"]: row for row in checkpoint["files"]}
    current, left_out = {}, []
    skipped = set()  # Line 4 (fix 7): a path the scan left out (a link, a secret) is never a change, nor a deletion.
    pending = [files_root]
    directory_count = entry_count = 0
    while pending:
        directory_count += 1
        if directory_count > MAX_WORKSPACE_SCAN_DIRECTORIES:
            raise ValueError("The project has too many folders for one patch")
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if cancel_check is not None and cancel_check():
                    raise WorkspaceExperimentCancellationError("Patch cancelled")
                entry_count += 1
                if entry_count > MAX_WORKSPACE_SCAN_ENTRIES:
                    raise ValueError("The project has too many files and folders for one patch")
                path = Path(entry.path)
                relative = path.relative_to(files_root).as_posix()
                metadata = path.lstat()
                if _is_link_or_reparse(metadata):
                    left_out.append({"path": relative, "reason": "a link"})
                    skipped.add(relative)
                elif stat.S_ISDIR(metadata.st_mode):
                    if entry.name not in _EXCLUDED_DIRECTORY_NAMES | _AGENT_SKIPPED_DIRECTORY_NAMES:
                        pending.append(path)
                elif stat.S_ISREG(metadata.st_mode):
                    if _looks_secret(entry.name):
                        left_out.append({"path": relative, "reason": "looks like a secret"})
                        skipped.add(relative)
                        continue
                    current[relative] = (path, metadata)
                    if len(current) > MAX_WORKSPACE_SNAPSHOT_FILES:
                        raise ValueError("The project has too many files for one patch")
    changes = []
    for relative in sorted((set(base) | set(current)) - skipped):
        row = base.get(relative)
        path, metadata = current.get(relative, (None, None))
        if metadata is not None and metadata.st_size > MAX_WORKSPACE_FILE_BYTES:
            left_out.append({"path": relative, "reason": "too large"})
            continue
        new = None if path is None else path.read_bytes()
        if row is not None and new is not None and hashlib.sha256(new).hexdigest() == row["sha256"]:
            continue
        if _QUOTED_NAME_CHARACTERS & set(relative):
            left_out.append({"path": relative, "reason": "a name git would quote"})
            continue
        old = None if row is None else _checkpoint_bytes(authority, row, cancel_check)
        # picfix1 fix round (1): a deletion is a picture only when the checkpoint's bytes were one, so a deleted text
        # file under a picture's name stays a text change in the patch.
        if images and relative.lower().endswith(IMAGE_SUFFIXES) and image_kind(relative, old if new is None else new):
            changes.append({"path": relative, "old": old, "new": new, "image": True,
                            "executable": bool(metadata is not None and metadata.st_mode & 0o111),
                            "change": "added" if row is None else "deleted" if path is None else "modified"})
            continue
        if _patch_lines(old) is None or _patch_lines(new) is None:
            left_out.append({"path": relative, "reason": "binary or not UTF-8 text"})
            continue
        changes.append({"path": relative, "old": old, "new": new,
                        "executable": bool(metadata is not None and metadata.st_mode & 0o111),
                        "change": "added" if row is None else "deleted" if path is None else "modified"})
    return checkpoint, changes, left_out


MAX_PATCH_SNAPSHOTS = 5  # Source210 (F3): changed files saved with a link; the patch holds them all.


IMAGE_MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}  # picfix1, IMAGE_SUFFIXES


def _snapshot_files(authority, experiment_id, changes, limit, cancel_check):
    """Source210 (F3): each changed file as it is now, in the product artifact store, so the person opens it from a
    link. Deleted and empty files have nothing to open. A copy that could not be saved is returned as an error row:
    the patch still holds that change."""
    from .product_artifacts import ProductArtifactCancellationError, ProductArtifactConflict
    saved, failed = [], []
    for item in changes:
        if len(saved) + len(failed) >= limit:
            break
        if not item["new"]:
            continue
        artifact_id = "sha256:" + hashlib.sha256(item["new"]).hexdigest()
        try:
            authority.artifact_store.put_bytes(
                item["new"], media_type=(IMAGE_MEDIA_TYPES[item["path"].rsplit(".", 1)[-1].lower()]
                                         if item.get("image") else "text/plain; charset=utf-8"),
                producer="workspaces.project_file",
                provenance={"experiment_id": experiment_id}, metadata={"path": item["path"]},
                cancel_check=cancel_check)
        except ProductArtifactCancellationError:
            raise
        except ProductArtifactConflict as error:
            # The same bytes are already saved with other details; the content id opens the same file.
            if authority.artifact_store.get(artifact_id) is None:
                failed.append({"path": item["path"], "error": type(error).__name__})
                continue
        except Exception as error:
            failed.append({"path": item["path"], "error": type(error).__name__})
            continue
        try:  # storage-engine rework 2: the same bytes may already be saved by other work; record the person's copy.
            authority.artifact_store.mark_imported(artifact_id, producer="workspaces.project_file")
        except Exception as error:
            failed.append({"path": item["path"], "error": type(error).__name__})
            continue
        saved.append({"path": item["path"], "artifact_id": artifact_id})
    return saved, failed


def project_patch(authority, experiment_id, *, cancel_check=None, snapshots=MAX_PATCH_SNAPSHOTS, left_out_limit=50,
                  pictures=True):
    """Source185: the copy's changes since its starting checkpoint, as one git-style patch beside its files.
    Source192: when the files came from a git repo the person listed, new files the repo ignores are left out (as
    `git add` would), and git_folder names the repo so the changes can also go to a branch there.
    picfix1: a changed picture (step 4b's rule) can't go in a text patch, so it is listed in `pictures`, each saved with
    a link (bounded as the scan bounds every file, and by MAX_IMAGE_BYTES), also when there is no text change. With
    pictures=False (copy retirement) it stays in left_out, as before."""
    checkpoint, changes, left_out = _project_changes(authority, experiment_id, cancel_check, images=pictures)
    git_folder = None
    source = project_git_source(authority, checkpoint)
    if source is not None:
        git_folder = source.folder
        changes, left_out = source.leave_out_ignored(changes, left_out)
    images = [item for item in changes if item.get("image")]
    changes = [item for item in changes if not item.get("image")]
    pieces, changed, total = [], [], 0
    for item in changes:
        piece = _file_patch(item["path"], item["old"], item["new"], "100755" if item["executable"] else "100644")
        total += len(piece.encode("utf-8"))
        if total > MAX_PATCH_BYTES:
            raise ValueError("The changes are too large for one patch file; give the person the changed files")
        pieces.append(piece)
        changed.append({"path": item["path"], "change": item["change"]})
    target = _root(authority) / _token(experiment_id) / PATCH_FILE
    data = "".join(pieces).encode("utf-8")
    if pieces:
        # Up to v0.1.65 a patch cut short left this one fixed name; anything there that can't be removed is a failure.
        target.with_name(PATCH_FILE + ".tmp").unlink(missing_ok=True)
        # A name of its own: two patches of one project made at once never write the same temporary file.
        descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix="." + PATCH_FILE + "-", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
            os.chmod(temporary, 0o644)  # mkstemp's 0600 would keep the person from opening the patch.
            os.replace(temporary, target)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
    else:
        target.unlink(missing_ok=True)  # No changes: an older patch must not be mistaken for this one.
    saved, failed = _snapshot_files(authority, experiment_id, changes, snapshots, cancel_check) if pieces else ([], [])
    shown, unsaved = _snapshot_files(authority, experiment_id, images, len(images), cancel_check)
    links = {row["path"]: row["artifact_id"] for row in shown}
    picture_rows = [{"path": item["path"], "change": item["change"],
                     **({"artifact_id": links[item["path"]]} if item["path"] in links else {})} for item in images]
    take = (" The files in pictures are not in the patch (pictures can't be): take each with it, from its link; a "
            "deleted one is removed by hand." if images else "")
    if unsaved:  # Fix round (2): a picture with no link is said to be where it still is.
        take += " A picture without a link could not be saved; it is still in AR's copy at its path."
    # A1: copy retirement asks for every left-out row (left_out_limit=None), to keep what the patch can't carry.
    return {"experiment_id": experiment_id, "patch_path": _host_path(target) if pieces else None,
            "files": changed, "left_out": left_out if left_out_limit is None else left_out[:left_out_limit],
            "left_out_count": len(left_out),
            "patch_bytes": len(data), "patch_sha256": hashlib.sha256(data).hexdigest(), "git_folder": git_folder,
            "snapshots": saved, "snapshot_errors": failed, "pictures": picture_rows, "picture_errors": unsaved,
            "apply": ("In the folder these files came from: git apply --check <patch_path>, then git apply "
                      "<patch_path> (or patch -p1 -i <patch_path>). The left_out files are not in the patch." + take
                      if pieces else ("No text changes; the change is the files in pictures." + take
                                      if images else "No changes since the project started."))}


# Source192: write a project's changes back as a new branch in the git repo the files came from (the person's
# 2026-10-31 design: "a working copy, written back when approved, as a branch on git projects"; git only in v1).
# AR uses the distro's own git with every setting that could run code turned off, and writes only new objects and one
# new branch ref: the person's working files, index, current branch and HEAD are never touched.
WRITE_BACK_BRANCH_PREFIX = "rocko/"
WRITE_BACK_AUTHOR = ("Agent Rocko", "rocko@agent-rocko.invalid")
MAX_WRITE_BACK_FILES = 200
_GIT_TIMEOUT_SECONDS = 30
_PERSON_GIT_KEYS = ("core.autocrlf", "core.ignorecase")  # What changes how a file's bytes or name map to the repo.
_PERSON_GIT_VALUES = {"core.autocrlf": {"true", "false", "input"}, "core.ignorecase": {"true", "false"}}


def _person_git_settings(folder):
    """The person's own git settings that change how bytes are stored (CRLF) or names match, read with their Windows
    git (read only). None when they couldn't be read (no Windows git, or it failed): then the repo's own config
    applies, and Source295 carries no uncommitted edits (line endings can't be told from edits)."""
    windows_git = shutil.which("git.exe")
    if not windows_git:
        return None
    try:
        from .python_environment_use import environment_without_selection
        done = subprocess.run([windows_git, "-C", folder, "config", "--get-regexp",
                               r"^core\.(autocrlf|ignorecase)$"], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=10, check=False, env=environment_without_selection())
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode not in (0, 1):  # 1: none of these keys is set, which is a reading too.
        return None
    found = {}
    for line in done.stdout.splitlines():
        key, _, value = line.strip().partition(" ")
        if key.lower() in _PERSON_GIT_KEYS and value.strip().lower() in _PERSON_GIT_VALUES[key.lower()]:
            found[key.lower()] = value.strip().lower()  # Later lines (repo over global over system) win.
    return tuple(sorted(found.items()))


class _GitFolder:
    """The distro's git on one repo, with nothing that could run code: no hooks, no fsmonitor, no system or global
    config, no prompts, no optional locks. Paths are given as names (ls-tree's are literal, never patterns)."""

    def __init__(self, folder, real, home, settings):
        self.folder, self.real = folder, real
        self.settings_read = settings is not None  # Source295: None means the person's git settings weren't read.
        settings = settings or ()
        git = shutil.which("git", path="/usr/bin:/bin")
        if git is None:
            raise ValueError("git is not installed in AR's Linux system, so a branch can't be written")
        home.mkdir(parents=True, exist_ok=True)
        self.command = [git, "-C", str(real), "-c", "safe.directory=*", "-c", "core.fsmonitor=false",
                        "-c", "core.hooksPath=/dev/null", "-c", "core.safecrlf=false", "-c", "core.splitIndex=false",
                        "-c", "core.untrackedCache=false", "-c", "commit.gpgSign=false", "-c", "gpg.program=false"]
        for key, value in settings:
            self.command += ["-c", f"{key}={value}"]
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "XDG_CONFIG_HOME": str(home / "config"),
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0",
                    "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
        self.prefix = ""

    def run(self, *arguments, data=None, env=None, check=True):
        try:
            done = subprocess.run([*self.command, *arguments], input=data, capture_output=True,
                                  env={**self.env, **(env or {})}, timeout=_GIT_TIMEOUT_SECONDS, check=False)
        except subprocess.TimeoutExpired:
            raise WorkspaceExperimentConflict(f"git {arguments[0]} took over {_GIT_TIMEOUT_SECONDS} s in "
                                              f"{self.folder}; nothing was written") from None
        if check and done.returncode:
            message = done.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no message"]
            raise WorkspaceExperimentConflict(f"git {arguments[0]} failed in {self.folder}: {message[0][:300]}")
        return done

    def at_top(self):
        """Run from the repo's top folder from here on, so every path given or read back is a full repo path."""
        done = self.run("rev-parse", "--show-toplevel", "--show-prefix", check=False)
        if done.returncode:
            return False
        lines = done.stdout.decode("utf-8", "replace").split("\n")
        self.command[2], self.prefix = lines[0], lines[1] if len(lines) > 1 else ""
        return bool(lines[0])

    def text(self, *arguments, **options):
        return self.run(*arguments, **options).stdout.decode("utf-8", "replace").strip()

    def repo_path(self, relative):
        return self.prefix + relative

    def leave_out_ignored(self, changes, left_out):
        """New files the repo ignores are left out, as `git add` would. Tracked files are never ignored."""
        added = [item["path"] for item in changes if item["change"] == "added"]
        if not added:
            return changes, left_out
        done = self.run("check-ignore", "-z", "--stdin",
                        data="".join(self.repo_path(path) + "\0" for path in added).encode(), check=False)
        if done.returncode in (0, 1):
            ignored = {path[len(self.prefix):] for path in done.stdout.decode("utf-8", "replace").split("\0") if path}
        else:
            # A path through a link in the repo makes git refuse the whole list: check one at a time. Such a path
            # counts as not ignored here; the write-back plan names it as a conflict.
            ignored = {path for path in added
                       if self.run("check-ignore", "-q", "--", self.repo_path(path), check=False).returncode == 0}
        return ([item for item in changes if item["path"] not in ignored],
                left_out + [{"path": path, "reason": "ignored by the repo"} for path in sorted(ignored)])


def project_git_source(authority, checkpoint):
    """The git repo a project's files came from, when they came from a folder the person listed; else None."""
    from .harness_settings import HarnessSettingsStore
    from .workspace_experiment_application_services import _resolve_folder
    workspace_id = checkpoint.get("workspace_id")
    try:
        listed = HarnessSettingsStore(authority.database_path.parents[1]).snapshot()["settings"].get(
            "copy_from_folders", [])
    except (OSError, ValueError, KeyError):
        return None
    for folder in listed:
        try:
            resolved, real = _resolve_folder(folder)
        except (OSError, ValueError, PermissionError):
            continue
        if "sha256:" + hashlib.sha256(str(real).encode("utf-8")).hexdigest() != workspace_id:
            continue
        git = _GitFolder(resolved, real, authority.database_path.parent / "write-back-home",
                         _person_git_settings(resolved))
        return git if git.at_top() else None  # Not a git repo: the patch is the hand-off.
    return None


_ROLE_WORDS = frozenset({"worker", "reviewer", "owner", "tester", "lead", "coder", "writer", "editor", "checker",
                         "builder", "planner", "agent"})


def _slug(text):
    slug = "".join(character if character.isascii() and character.isalnum() else "-" for character in text.lower())
    return "-".join(part for part in slug.split("-") if part)


def _project_name(experiment_id, capsule_id):
    """Source193 (P192W): the capsule's name without its role word (greet-fix-worker -> greet-fix); a bare role
    name falls back to the copy's own id."""
    words = _slug(capsule_id or "").split("-")
    while words and words[-1] in _ROLE_WORDS:
        words.pop()
    return "-".join(word for word in words if word) or _slug(experiment_id.lower().removeprefix("new-project-"))


def _branch_name(git, name):
    slug = name[:40].strip("-") or "project"
    for number in range(1, 100):
        branch = WRITE_BACK_BRANCH_PREFIX + slug + ("" if number == 1 else f"-{number}")
        if git.run("rev-parse", "--verify", "--quiet", "refs/heads/" + branch, check=False).returncode:
            return branch
    raise WorkspaceExperimentConflict(f"{WRITE_BACK_BRANCH_PREFIX}{slug} and -2 to -99 already exist in the repo")


def _line_counts(old, new):
    import difflib
    added = removed = 0
    for line in difflib.unified_diff(_patch_lines(old), _patch_lines(new), n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def _refuse_clash_marks(authority, experiment_id, changes):
    """merge1 (addition 3): nothing with AR's clash marks leaves the copy. The write-back (its prepare and the write
    itself) is refused while a file AR's record holds as written with marks still has them; only those paths are
    looked at, so a project file that legitimately holds "<<<<<<<" is never taken for a clash."""
    from .cli_job_fabric import clash_paths, has_marks
    try:
        recorded = set(clash_paths(authority, experiment_id))
    except (ValueError, OSError) as error:
        raise WorkspaceExperimentConflict("AR's record of clash marks in this project could not be read, so "
                                          "nothing is written back") from error
    left = [item["path"] for item in changes if item["path"] in recorded
            and has_marks(bytes(item["new"] or b"").decode("utf-8", "replace"))]
    if left:
        raise WorkspaceExperimentConflict("These files still carry AR's clash marks, so nothing is written back: "
                                          + ", ".join(left[:20]) + (f" and {len(left) - 20} more" if len(left) > 20
                                                                    else "") + ". A worker resolves them first.")


def _write_back_plan(authority, experiment_id, cancel_check, capsule_id=None):
    """What a write-back would do, computed again on every call: the files, their new blobs, the branch, and every
    reason it can't go ahead. Writes nothing anywhere."""
    checkpoint, changes, left_out = _project_changes(authority, experiment_id, cancel_check, images=True)
    _refuse_clash_marks(authority, experiment_id, changes)  # merge1 (addition 3)
    git = project_git_source(authority, checkpoint)
    if git is None:
        raise ValueError("This project's files didn't come from a git repo in Folders Rocko may copy from, so there "
                         "is no branch to write; give the person the patch (action patch) instead")
    changes, left_out = git.leave_out_ignored(changes, left_out)
    head = git.run("rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False)
    if head.returncode:
        raise WorkspaceExperimentConflict(f"The repo in {git.folder} has no commit yet, so there is nothing to "
                                          "branch from; give the person the patch instead")
    head = head.stdout.decode().strip()
    head_ref = git.text("symbolic-ref", "-q", "HEAD", check=False) or None  # None: a detached HEAD.
    if len(changes) > MAX_WRITE_BACK_FILES:
        raise ValueError(f"{len(changes)} changed files is over {MAX_WRITE_BACK_FILES} for one write-back; give the "
                         "person the patch instead")
    # Filters (git-lfs and the like) run code from the repo's config on hash-object: those files are left out.
    if changes:
        listing = "".join(git.repo_path(item["path"]) + "\0" for item in changes).encode()  # From the top.
        fields = git.run("check-attr", "-z", "--stdin", "filter", data=listing).stdout.decode("utf-8", "replace")
        fields = fields.split("\0")
        filtered = {fields[index][len(git.prefix):] for index in range(0, len(fields) - 2, 3)
                    if fields[index + 2] not in ("unspecified", "unset", "")}
        left_out += [{"path": path, "reason": "the repo runs a filter on it"} for path in sorted(filtered)]
        changes = [item for item in changes if item["path"] not in filtered]
    # The last commit's entries for every path and its folders: a submodule or a link on the way is a conflict.
    names = set()
    for item in changes:
        parts = git.repo_path(item["path"]).split("/")
        names.update("/".join(parts[:end]) for end in range(1, len(parts) + 1))
    tree = {}
    if names:
        # Literal names, never patterns (check-ignore refuses literal mode, so it is set for this call only).
        listed = git.run("ls-tree", "-z", "--full-tree", head, "--", *sorted(names),
                         env={"GIT_LITERAL_PATHSPECS": "1"}).stdout
        for record in listed.decode("utf-8", "replace").split("\0"):
            if record:
                meta, _, name = record.partition("\t")
                mode, kind, oid = meta.split(" ")
                tree[name] = (mode, kind, oid)
    files, conflicts, carried = [], [], []
    for item in changes:
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError("Write-back cancelled")
        path = git.repo_path(item["path"])
        parts = path.split("/")
        blocked = [tree["/".join(parts[:end])][0] for end in range(1, len(parts))
                   if tree.get("/".join(parts[:end]), ("040000",))[0] != "040000"]
        if blocked:
            conflicts.append({"path": item["path"], "reason": "inside a submodule or a link in the repo"})
            continue
        entry = tree.get(path)
        if entry is not None and entry[0] not in ("100644", "100755"):
            conflicts.append({"path": item["path"], "reason": "a submodule or a link in the repo"})
            continue
        working = _working_bytes(git, path)
        if working is _OBSTRUCTED:
            conflicts.append({"path": item["path"], "reason": "a parent path in the working folder is not a directory"})
            continue
        if item["change"] == "added":
            if entry is not None:
                conflicts.append({"path": item["path"], "reason": "already in the repo's last commit"})
                continue
            if working is not _ABSENT:
                conflicts.append({"path": item["path"], "reason": "a file of this name is in the working folder "
                                  "(not committed)"})
                continue
        else:
            if entry is None:
                conflicts.append({"path": item["path"], "reason": "not in the repo's last commit"})
                continue
            # Auditor 203000 item 6: the working folder decides. The copy started from these bytes; if the person's
            # working file still holds them, nothing changed since, even when the last commit differs (the copy
            # carries their uncommitted edits, and so will the new branch: the plan says so).
            stored = git.text("hash-object", "--path=" + path, "--stdin", data=item["old"] or b"")
            if working != (item["old"] or b""):
                conflicts.append({"path": item["path"], "reason": "removed from the working folder since the copy "
                                  "was made" if working is _ABSENT else "changed in the repo since the copy was made "
                                  "(uncommitted edits, or a newer commit)" if stored != entry[2] else
                                  "changed in the working folder since the copy was made (uncommitted edits)"})
                continue
            if stored != entry[2]:
                if not git.settings_read:
                    conflicts.append({"path": item["path"], "reason": "differs from the repo's last commit, and your "
                                      "git settings couldn't be read to tell your edits from line endings"})
                    continue
                carried.append(item["path"])
        blob = None
        if item["new"] is not None:
            blob = git.text("hash-object", "--path=" + path, "--stdin", data=item["new"])
        # Source296 (kick-off 2): the candidate's executable bit, so the branch matches the plan and the patch. A
        # removal writes no blob and keeps the last commit's mode.
        mode = (entry[0] if item["new"] is None and entry is not None
                else "100755" if item["executable"] else "100644")
        added_lines, removed_lines = (0, 0) if item.get("image") else _line_counts(item["old"], item["new"])
        files.append({"path": item["path"], "change": item["change"], "mode": mode, "blob": blob,
                      "lines_added": added_lines, "lines_removed": removed_lines})
    branch = _branch_name(git, _project_name(experiment_id, capsule_id))
    # Source193 (gap 3): what the person approves, in one line on the approval card; write_back checks it again.
    on = head_ref.removeprefix("refs/heads/") if head_ref else "a detached HEAD"
    shown = ", ".join(f"{row['path']} ({row['change']}, +{row['lines_added']} -{row['lines_removed']})"
                      for row in files[:20]) + (f" and {len(files) - 20} more" if len(files) > 20 else "")
    summary = (f"{len(files)} file{'' if len(files) == 1 else 's'} as one new commit on the new branch {branch}, "
               f"made from the last commit on {on} ({head[:12]}) in {git.folder}: {shown or 'none'}")
    if carried:
        summary += (f". The new branch also carries your own uncommitted edits in {', '.join(carried[:20])}"
                    + (f" and {len(carried) - 20} more" if len(carried) > 20 else "")
                    + " (the copy started from them)")
    plan = {"experiment_id": experiment_id, "folder": git.folder, "prefix": git.prefix, "head": head,
            "head_ref": head_ref, "branch": branch, "files": files, "summary": summary,
            "conflicts": conflicts, "left_out": left_out[:50], "left_out_count": len(left_out)}
    plan["plan_sha256"] = hashlib.sha256(_canonical_bytes(plan)).hexdigest()
    return git, plan


_ABSENT = object()
_OBSTRUCTED = object()


def _working_bytes(git, repo_path):
    """The real working-tree bytes of one repo path, read only: _ABSENT when nothing is there, _OBSTRUCTED when an
    ancestor path is not a directory, or a marker that never equals file bytes when a link, a folder or an oversized
    file is there (a conflict either way)."""
    top = Path(git.command[2])
    current = top
    for part in repo_path.split("/"):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return _ABSENT
        except NotADirectoryError:
            return _OBSTRUCTED
        if stat.S_ISLNK(info.st_mode):
            return "a link"
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_WORKSPACE_FILE_BYTES:
        return "not a regular file of a size AR reads"
    # The copy-in read these same working-tree files (copy_folder_authority roots at the real folder), so the start
    # bytes are working bytes and an exact compare is right; no link is followed on the last step either.
    with os.fdopen(os.open(current, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as handle:
        return handle.read(MAX_WORKSPACE_FILE_BYTES + 1)


def _make_room(authority, target, cancel_check):
    """A1 (2026-11-16): at the copy limit, the oldest copy of a conversation unused past the setting is cleared
    (workspace_copy_retirement, which AR attaches as make_room once it serves) before this creation is refused. It
    runs before the write lock, which clearing takes itself; the limit check under the lock stays the last word."""
    make_room = getattr(authority, "make_room", None)
    if not callable(make_room) or target.exists() or target.is_symlink():
        return
    try:
        if len(list_experiments(authority)["experiments"]) >= MAX_EXPERIMENTS:
            make_room(cancel_check=cancel_check)
    except WorkspaceExperimentCancellationError:
        raise
    except Exception:
        pass  # Clearing wrote its own row; the check under the lock refuses as before.


def write_back_prepare(authority, experiment_id, *, capsule_id, cancel_check=None):
    """Source192: the exact write-back the person would approve. Nothing is written anywhere."""
    _, plan = _write_back_plan(authority, experiment_id, cancel_check, capsule_id)
    ready = bool(plan["files"]) and not plan["conflicts"]
    plan["next"] = ({"action": "write_back", "capsule_id": capsule_id, "plan_sha256": plan["plan_sha256"],
                     "branch": plan["branch"], "files": [row["path"] for row in plan["files"]],
                     "summary": plan["summary"]} if ready else None)
    plan["say"] = (
        "Show the person this plan in your reply: " + plan["summary"] + ". Then call `next` exactly: it waits for "
        "their approval, on a card that shows the same summary. Their working files and current branch are not "
        "changed." if ready else
        "Nothing to write: no changed files." if not plan["files"] and not plan["conflicts"] else
        "It can't be written as a branch: tell the person the conflicts. They can commit or stash their own edits "
        "and copy the files again, or apply the patch (action patch) themselves.")
    return plan


def write_back(authority, experiment_id, *, capsule_id, plan_sha256, branch, files, summary, cancel_check=None):
    """Source192: after the person approved this exact call, write the planned files as a new commit on a new branch.
    The plan is computed again and must match exactly, its summary too (Source193); the branch must not exist yet."""
    git, plan = _write_back_plan(authority, experiment_id, cancel_check, capsule_id)
    if plan["plan_sha256"] != plan_sha256 or plan["branch"] != branch or [
            row["path"] for row in plan["files"]] != list(files) or plan["summary"] != summary:
        raise WorkspaceExperimentConflict("The project, the repo or its branches changed since this write-back was "
                                          "prepared; call write_back_prepare again and show the person the new plan")
    if plan["conflicts"] or not plan["files"]:
        raise WorkspaceExperimentConflict("This write-back has conflicts or no files; nothing was written")
    _, changes, _ = _project_changes(authority, experiment_id, cancel_check, images=True)
    content = {item["path"]: item["new"] for item in changes}
    entries = []
    for row in plan["files"]:
        path = git.repo_path(row["path"])
        if row["blob"] is None:
            entries.append(f"0 {'0' * len(plan['head'])}\t{path}\0")
            continue
        written = git.text("hash-object", "-w", "--path=" + path, "--stdin", data=content[row["path"]])
        if written != row["blob"]:
            raise WorkspaceExperimentConflict(f"{row['path']} changed while it was written; nothing was branched")
        entries.append(f"{row['mode']} {written}\t{path}\0")
    descriptor, name = tempfile.mkstemp(dir=_root(authority) / _token(experiment_id), prefix=".write-back-",
                                        suffix=".index")
    os.close(descriptor)
    index = Path(name)
    private = {"GIT_INDEX_FILE": str(index)}
    try:
        index.unlink(missing_ok=True)  # git refuses an empty index file; only its unique name is kept.
        git.run("read-tree", plan["head"], env=private)
        git.run("update-index", "-z", "--index-info", data="".join(entries).encode("utf-8"), env=private)
        tree = git.text("write-tree", env=private)
    finally:
        index.unlink(missing_ok=True)
        index.with_name(index.name + ".lock").unlink(missing_ok=True)
    name, email = WRITE_BACK_AUTHOR
    identity = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email}
    message = (f"Agent Rocko: changes from project {experiment_id}\n\nWritten back from AR's working copy after the "
               f"person approved plan {plan_sha256[:16]} ({len(plan['files'])} files).\n")
    commit = git.text("commit-tree", "--no-gpg-sign", tree, "-p", plan["head"], "-F", "-",
                      data=message.encode("utf-8"), env=identity)
    git.run("update-ref", "-m", "Agent Rocko write-back", "refs/heads/" + branch, commit, "0" * len(commit))
    on = plan["head_ref"].removeprefix("refs/heads/") if plan["head_ref"] else plan["head"][:12]
    return {"branch": branch, "commit": commit, "folder": plan["folder"], "based_on": plan["head"],
            "files": [{key: row[key] for key in ("path", "change", "lines_added", "lines_removed")}
                      for row in plan["files"]],
            "left_out": plan["left_out"], "left_out_count": plan["left_out_count"],
            "how": (f"In {plan['folder']}: git diff {on}...{branch} shows the changes; git switch {branch} to try "
                    f"them; git merge {branch} to keep them. Their working files and current branch were not "
                    "changed."),
            "undo": {"action": "write_back_undo", "branch": branch, "commit": commit}}


def write_back_undo(authority, experiment_id, *, branch, commit, cancel_check=None):
    """Source192: delete a branch AR wrote, only while it still points at AR's own commit."""
    receipt = read_experiment(authority, experiment_id)
    git = project_git_source(authority, authority.get_snapshot(receipt["checkpoint_id"]))
    if git is None:
        raise ValueError("This project's files didn't come from a git repo in Folders Rocko may copy from")
    if not isinstance(branch, str) or not branch.startswith(WRITE_BACK_BRANCH_PREFIX):
        raise PermissionError(f"Only branches AR wrote ({WRITE_BACK_BRANCH_PREFIX}...) can be removed this way")
    if not isinstance(commit, str) or len(commit) not in (40, 64) or set(commit) - set("0123456789abcdef"):
        raise ValueError("commit must be the full commit id write_back returned")
    current = git.run("rev-parse", "--verify", "--quiet", "refs/heads/" + branch, check=False)
    if current.returncode or current.stdout.decode().strip() != commit:
        raise WorkspaceExperimentConflict(f"{branch} no longer points at AR's commit {commit[:12]}; left as it is")
    header = git.text("cat-file", "commit", commit).split("\n\n", 1)[0].split("\n")
    if not any(line.startswith("author ") and f"<{WRITE_BACK_AUTHOR[1]}>" in line for line in header):
        raise PermissionError(f"{commit[:12]} was not written by AR; {branch} is left as it is")
    git.run("update-ref", "-d", "refs/heads/" + branch, commit)
    return {"branch": branch, "removed": True, "commit": commit, "folder": git.folder}


def experiment_cleanup_review(authority, experiment_id, *, pending=False, cancel_check=None, native_runner=None):
    connection = authority._connect()
    try:
        # Wave 19.5 & review P2-5: the review takes no write lock and closes its short read transaction before
        # inspecting files on disk (in this rollback-journal store a held read lock/cursor would stall every
        # writer's commit); remove_experiment recomputes this exact review under its BEGIN IMMEDIATE.
        return _cleanup_review(authority, connection, experiment_id, pending, cancel_check, native_runner)[1]
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        connection.close()


def remove_experiment(authority, experiment_id, *, review_sha256, pending=False, cancel_check=None, native_runner=None):
    if not isinstance(review_sha256, str) or len(review_sha256) != 64:
        raise ValueError("Exact experiment cleanup review is required")
    connection = authority._connect()
    try:
        # Same guard as materialization. Future execution bindings must also
        # retain this ownership exclusion or explicitly mark their receipt busy.
        connection.execute("BEGIN IMMEDIATE")
        target, review, logs, marker = _cleanup_review(authority, connection, experiment_id, pending, cancel_check, native_runner)
        if review["review_sha256"] != review_sha256:
            raise WorkspaceExperimentConflict("Experiment changed; inspect cleanup again")
        if cancel_check is not None and cancel_check():
            raise WorkspaceExperimentCancellationError("Experiment cleanup cancelled")
        # Both resolved target and complete bounded tree were checked above.
        # Leave the ownership receipt until last so interrupted deletion can be
        # reviewed again. Never touch the source workspace or checkpoint CAS.
        for child in (() if marker is not None else target.iterdir()):
            if child.name == "receipt.json":
                continue
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        for value in logs.values():
            if cancel_check is not None and cancel_check():
                raise WorkspaceExperimentCancellationError('Experiment cleanup cancelled')
            value['path'].unlink(missing_ok=True)
        if not pending:
            connection.execute('DELETE FROM workspace_command_runs WHERE experiment_id=?', (experiment_id,))
        # Keep the ownership receipt until both file cleanup and the durable
        # history deletion succeed. On failure a fresh review can finish safely.
        connection.execute('COMMIT')
        # Atomically move ownership outside the directory before its last
        # removal. Either location remains reviewable after a crash/error;
        # a missing receipt alone never authorizes deleting a leftover path.
        if marker is None:
            marker = _cleanup_marker(target)
            (target / "receipt.json").rename(marker)
            _fsync_directory(target)
            _fsync_directory(target.parent)
        if target.exists() or target.is_symlink():
            _directory(target).rmdir()
            _fsync_directory(target.parent)
        marker.unlink()
        _fsync_directory(target.parent)
        return {"schema_version": 1, "experiment_id": experiment_id, "pending": pending,
                "review_sha256": review_sha256, "freed_bytes": review["reclaimable_bytes"],
                "removed_test_runs": review["test_run_count"],
                "checkpoint_preserved": True, "removed": True}
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        connection.close()
