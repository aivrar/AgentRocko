"""Qualified maintenance update of the guardian, outside the six-file runtime envelope.

Requires a stopped installation. Reuses the native ownership guard and Windows'
atomic file replacement; never changes the runtime envelope or retained state.
The old binary and a durable exact-input journal survive interruption. This is a
maintenance tool, not an automatic in-app bootstrap or an application dependency.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def plain(path):
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            require(not (part.lstat().st_file_attributes & 0x400), f"Reparse path refused: {part}")
    return path


def digest(path, limit=8 * 1024 * 1024):
    path = plain(path)
    require(path.is_file() and 0 < path.stat().st_size <= limit, f"Invalid bounded file: {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path, expected=None):
    observed = digest(path, 1024 * 1024)
    require(expected is None or observed == expected, "Qualification digest differs")
    return json.loads(path.read_bytes())


def atomic_json(path, value):
    descriptor, temporary = tempfile.mkstemp(prefix=".guardian-update-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(json.dumps(value, indent=2, allow_nan=False).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


@contextmanager
def installation_mutex(root):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_uint,
                                  ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    kernel.CreateFileW.restype = ctypes.c_void_p
    identity = hashlib.sha256(str(root).encode("utf-8")).hexdigest()
    handle = kernel.CreateMutexW(None, 1, f"Global\\AgentRockoGuardian_{identity}")
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    if error == 183:
        kernel.CloseHandle(handle)
        raise ValueError("Stop the application: another guardian owns this installation")
    try:
        # Share the native/backup exclusive handle, including case and short-name
        # aliases. OPEN_ALWAYS preserves a stale marker; existence is not ownership.
        lock_path = plain(root / "guardian-state/instance.lock")
        file_handle = kernel.CreateFileW(str(lock_path), 0xC0000000, 0, None, 4, 0x80, None)
        if file_handle == ctypes.c_void_p(-1).value:
            error = ctypes.get_last_error()
            if error in (32, 33):
                raise ValueError("Stop the application: another guardian or maintenance process owns this installation")
            raise ctypes.WinError(error)
        try:
            yield
        finally:
            kernel.CloseHandle(file_handle)
    finally:
        kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def replace_file(target, source, backup=None):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.ReplaceFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                   ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    kernel.ReplaceFileW.restype = ctypes.c_int
    if not kernel.ReplaceFileW(str(target), str(source), str(backup) if backup else None, 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


MAX_RETAINED_RESOLVED_UPDATES = 16
RESOLVED_UPDATE_PHASES = ("completed", "rolled_back")
# Only the files this tool writes; a folder holding anything else is never removed.
UPDATE_FOLDER_FILES = {"update.json", "prior.exe", "candidate.exe", "restore.exe"}
MAX_UPDATE_INVENTORY = 4096


def prune_resolved_updates(updates_root, keep_token, installed_sha256, retain=MAX_RETAINED_RESOLVED_UPDATES):
    """Remove old settled guardian-updates/<token> folders; caller owns the installation mutex.

    Keeps the active update folder, every unresolved or unreadable folder, every
    completed handoff for the installed launcher (the runtime-storage gate needs
    it) and the newest `retain` other settled folders with their prior binaries.
    """
    updates_root = plain(updates_root)
    if not updates_root.is_dir():
        return []
    settled = []
    for index, entry in enumerate(updates_root.iterdir()):
        require(index < MAX_UPDATE_INVENTORY, "Guardian maintenance inventory exceeds its bound")
        if entry.name == keep_token or not re.fullmatch(r"[0-9a-f]{64}", entry.name):
            continue
        try:
            entry = plain(entry)
            if entry.is_symlink() or not entry.is_dir():
                continue
            journal = plain(entry / "update.json")
            record = read_json(journal)
            stamp = journal.stat().st_mtime_ns
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or record.get("phase") not in RESOLVED_UPDATE_PHASES:
            continue
        intent = record.get("intent") if isinstance(record.get("intent"), dict) else {}
        if record["phase"] == "completed" and intent.get("candidate_sha256") == installed_sha256:
            continue
        settled.append((stamp, entry.name, entry))
    settled.sort(reverse=True)
    removed = []
    for _, _, entry in settled[retain:]:
        try:
            names = {child.name for child in entry.iterdir()}
            if not names <= UPDATE_FOLDER_FILES or any(
                    (entry / name).is_symlink() or not (entry / name).is_file() for name in names):
                continue
            # The record goes last, so an interrupted prune leaves a folder that still reads as settled.
            for name in sorted(names - {"update.json"}) + ["update.json"]:
                (entry / name).unlink(missing_ok=True)
            entry.rmdir()
        except OSError:
            continue
        removed.append(entry.name)
    return removed


def prune_resolved_updates_quietly(updates_root, keep_token, installed):
    # Housekeeping never changes an update's outcome.
    try:
        return prune_resolved_updates(updates_root, keep_token, digest(installed))
    except (OSError, ValueError):
        return []


def guardian_observation(executable):
    result = subprocess.run([str(executable), "--guardian-status"], capture_output=True,
                            text=True, timeout=15, check=True)
    value = json.loads(result.stdout)
    require(isinstance(value, dict) and value.get("guardian_id") == "agent-rocko.windows-guardian/1", "Unknown guardian identity")
    require(value.get("active_build_id") is not None, "Missing active runtime identity")
    for key in ("pending_replacement", "recovery_required", "safe_mode"):
        require(value.get(key) is False, f"Guardian has unresolved {key}")
    return value


def guardian_status(executable):
    return guardian_observation(executable)["active_build_id"]


def storage_capabilities(value):
    if value is None:
        return None
    require(isinstance(value, dict) and set(value) == {
        'schema', 'runtime_archive_sha256', 'runtime_helper_sha256'}
        and type(value['schema']) is int and value['schema'] == 1
        and all(isinstance(value[key], str) and re.fullmatch('[0-9a-f]{64}', value[key])
            for key in ('runtime_archive_sha256', 'runtime_helper_sha256')),
        'Invalid guardian runtime storage capability')
    return value


def require_stopped_processes(root):
    # Fixed query, no installation paths interpolated into shell source. This
    # also catches a surviving runtime child and differently cased launch paths.
    command = ("$ErrorActionPreference='Stop'; "
               "@(Get-CimInstance Win32_Process -Filter "
               "\"Name='AgentRocko.exe' OR Name='AgentRockoRuntime.exe'\" | "
               "Select-Object -ExpandProperty ExecutablePath) | ConvertTo-Json -Compress")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, text=True, timeout=20, check=True)
    paths = json.loads(result.stdout) if result.stdout.strip() else []
    paths = paths if isinstance(paths, list) else [paths]
    for path in paths:
        require(isinstance(path, str) and bool(path), "Cannot identify a running guardian/runtime process")
        require(os.path.normcase(str(Path(path).parent)) != os.path.normcase(str(root)),
                "Stop the application: a guardian or runtime process is still running")


def update(root, candidate, prior_sha256, candidate_sha256, qualification, qualification_sha256):
    require(os.name == "nt", "Windows is required")
    require(all(re.fullmatch(r"[0-9a-f]{64}", value) for value in
                (prior_sha256, candidate_sha256, qualification_sha256)), "Expected hashes must be lowercase SHA-256")
    root, candidate, qualification = map(plain, (root, candidate, qualification))
    installed = root / "AgentRocko.exe"
    state = plain(root / "guardian-state")
    active = plain(state / "active.guard")
    require(root.is_dir() and state.is_dir(), "Installation is missing")
    require(candidate != installed, "Candidate must be outside the installed executable")
    require(prior_sha256 != candidate_sha256, "Guardian versions must differ")
    require(digest(candidate) == candidate_sha256, "Candidate binary digest differs")
    proof = read_json(qualification, qualification_sha256)
    guardian = proof.get("guardian") if isinstance(proof, dict) else None
    require(isinstance(proof, dict) and proof.get("status") == "passed"
            and isinstance(guardian, dict) and guardian.get("sha256") == candidate_sha256,
            "Passing native qualification does not bind the candidate")
    require(type(guardian.get("bytes")) is int and guardian.get("bytes") == candidate.stat().st_size,
            "Qualified binary size differs")
    with installation_mutex(root):
        require_stopped_processes(root)
        require(not (state / "pending.guard").exists()
                and not (state / "wsl-replacement/pending.guard").exists(), "Replacement is pending")
        build_id = guardian_status(installed)
        active_hash = digest(active)
        intent = {"schema_version": 1, "active_build_id": build_id, "active_guard_sha256": active_hash,
                  "prior_sha256": prior_sha256, "candidate_sha256": candidate_sha256,
                  "qualification_sha256": qualification_sha256}
        token = hashlib.sha256(json.dumps(intent, sort_keys=True).encode()).hexdigest()
        journal_root = plain(state / "guardian-updates" / token)
        journal_root.mkdir(parents=True, exist_ok=True)
        journal_path = plain(journal_root / "update.json")
        backup = plain(journal_root / "prior.exe")
        if journal_path.exists():
            journal = read_json(journal_path)
            require(isinstance(journal, dict) and journal.get("intent") == intent, "Interrupted update intent differs")
            require(journal.get("phase") in ("prepared", "completed"), "Previous update was rolled back")
        else:
            require(digest(installed) == prior_sha256 and not backup.exists(), "Installed prior binary differs")
            journal = {"intent": intent, "phase": "prepared", "runtime_envelope_changed": False}
            atomic_json(journal_path, journal)
        observed = digest(installed)
        replayed = observed == candidate_sha256
        if not replayed:
            require(observed == prior_sha256 and not backup.exists(), "Ambiguous guardian update state")
            staged = plain(journal_root / "candidate.exe")
            if not staged.exists():
                with candidate.open("rb") as source, staged.open("xb") as destination:
                    destination.write(source.read())
                    destination.flush()
                    os.fsync(destination.fileno())
            require(digest(staged) == candidate_sha256, "Staged binary differs")
            require(digest(active) == active_hash and digest(installed) == prior_sha256,
                    "Installation changed before guardian handoff")
            replace_file(installed, staged, backup)
        require(digest(backup) == prior_sha256, "Retained prior guardian differs")
        try:
            require(digest(installed) == candidate_sha256, "Installed guardian differs after handoff")
            require(guardian_status(installed) == build_id and digest(active) == active_hash,
                    "Candidate did not preserve the runtime identity")
            capabilities = storage_capabilities(guardian_observation(installed).get('storage_capabilities'))
        except Exception:
            # A separately copied prior keeps the original rollback binary retained.
            restore = plain(journal_root / "restore.exe")
            if not restore.exists():
                with restore.open("xb") as output:
                    output.write(backup.read_bytes())
                    output.flush()
                    os.fsync(output.fileno())
            require(digest(restore) == prior_sha256, "Staged guardian restoration differs")
            replace_file(installed, restore)
            require(digest(installed) == prior_sha256, "Guardian restoration needs manual recovery")
            journal["phase"] = "rolled_back"
            atomic_json(journal_path, journal)
            prune_resolved_updates_quietly(journal_root.parent, token, installed)
            raise
        journal["storage_capabilities"] = capabilities
        journal["phase"] = "completed"
        atomic_json(journal_path, journal)
        prune_resolved_updates_quietly(journal_root.parent, token, installed)
        return {"accepted": True, "replayed": replayed, "journal": str(journal_path), **journal}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--prior-sha256", required=True)
    parser.add_argument("--candidate-sha256", required=True)
    parser.add_argument("--qualification", type=Path, required=True)
    parser.add_argument("--qualification-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(update(args.installation, args.candidate, args.prior_sha256, args.candidate_sha256,
                            args.qualification, args.qualification_sha256)))


if __name__ == "__main__":
    main()
