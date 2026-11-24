"""Durable native-runtime use holds, shared by launch and tree mutation.

Claims do not expire with the controller process. Only the fleet's existing
exact-stop path may remove its own claim. No process scan or guessed cleanup.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import json
from itertools import islice
import os
from pathlib import Path
import re
import time
import uuid

from .bounded_json import read_bounded_bytes
from .component_transaction import ComponentDriverError, ComponentExecutionLockBusy, component_execution_lock

_COMPONENT = re.compile(r"[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_CLAIM = re.compile(r"use-[0-9a-f]{32}\Z")
_FIELDS = frozenset({"claim_id", "component_id", "install_root",
                     "configuration_sha256", "runtime_identity_sha256"})
_CLEANUP_WAIT_SECONDS = 5.0


class NativeComponentInUse(ComponentDriverError):
    """Native component mutation cannot prove there are no runtime users."""


def validate_native_runtime_use(value):
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise NativeComponentInUse("native runtime use fields differ")
    for field, pattern in (("claim_id", _CLAIM), ("component_id", _COMPONENT),
                           ("configuration_sha256", _DIGEST),
                           ("runtime_identity_sha256", _DIGEST)):
        if not isinstance(value[field], str) or pattern.fullmatch(value[field]) is None:
            raise NativeComponentInUse(f"native runtime use {field} is invalid")
    root = value["install_root"]
    if not isinstance(root, str) or len(root) > 4096 or not Path(root).is_absolute():
        raise NativeComponentInUse("native runtime use root must be absolute")
    if len(_bytes(value)) > 8192:
        raise NativeComponentInUse("native runtime use exceeds its byte limit")
    return dict(value)


def new_native_runtime_use(runtime, configuration):
    root = runtime.native_component_root
    if root is None:
        return None
    return validate_native_runtime_use({
        "claim_id": "use-" + uuid.uuid4().hex,
        "component_id": runtime.component_id,
        "install_root": str(root),
        "configuration_sha256": configuration.semantic_sha256,
        "runtime_identity_sha256": runtime.runtime_identity_sha256,
    })


def _directory(path):
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise NativeComponentInUse("native runtime use directories must be real")


_GONE = "native runtime folder is gone; review the load again"


@contextmanager
def _use_lock(install_root, component_id, *, wait_seconds=0, existing=False):
    """existing=True (claims and exact cleanup, Source350a): the runtime folder's parent must already be there. The
    runtime folder and its lock folders are made one level at a time, never with their parents, so a release
    removed after a load resolved it is refused (NativeComponentInUse) instead of being recreated as an empty folder
    at the old name."""
    if not isinstance(component_id, str) or _COMPONENT.fullmatch(component_id) is None:
        raise NativeComponentInUse("native runtime component id is invalid")
    root = Path(os.path.abspath(install_root))
    directory = root / ".component-runtime-use" / component_id
    for path in (root, directory.parent, directory, directory / "uses"):
        _directory(path)
    if existing:
        try:
            for path in (root, directory.parent):
                path.mkdir(exist_ok=True)
            directory.mkdir(exist_ok=True, mode=0o700)  # The same modes the parents=True mkdir gave them.
        except FileNotFoundError as error:
            raise NativeComponentInUse(_GONE) from error
    # Separate from component transaction locking: this also covers different
    # state roots that use the same installed native component directory.
    # New work stays non-blocking. Exact cleanup may briefly wait for another
    # owner's transition, but exhaustion retains the claim for a later retry.
    deadline = time.monotonic() + wait_seconds
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(component_execution_lock(directory, blocking=False, create=not existing))
                break
            except FileNotFoundError as error:
                if not existing:
                    raise
                raise NativeComponentInUse(_GONE) from error
            except ComponentExecutionLockBusy:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(.025, remaining))
        yield directory / "uses"


def _bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _exact_claim(path, value):
    if path.is_symlink() or not path.is_file():
        raise NativeComponentInUse("native runtime use claim is not a regular file")
    if read_bounded_bytes(path, max_bytes=8192) != _bytes(value):
        raise NativeComponentInUse("native runtime use claim differs from its saved owner")


def _bounded_directories(root):
    _directory(root)
    if not root.exists():
        return ()
    children = tuple(islice(root.iterdir(), 257))
    if len(children) > 256:
        raise NativeComponentInUse("native maintenance staging exceeds its safety limit")
    for path in children:
        _directory(path)
    return children


def assert_no_pending_native_maintenance(install_root, component_id, *, transaction_id=None, allow_releases=False):
    """Existing staged trees are durable writer intent, including after a crash."""
    root = Path(install_root)
    for transaction in _bounded_directories(root / ".component-transactions"):
        if transaction.name == transaction_id:
            continue
        step = transaction / "components" / component_id
        if step.exists() or step.is_symlink():
            raise NativeComponentInUse("Native component maintenance is incomplete; recover it before loading or changing this engine")
    if not allow_releases:
        release_root = root / ".component-releases"
        _directory(release_root)
        releases = tuple(islice(release_root.iterdir(), 257)) if release_root.exists() else ()
        if len(releases) > 256:
            raise NativeComponentInUse("component release records exceed the safety bound")
        pack_quarantines = set()
        for work in releases:
            if work.is_symlink():
                raise NativeComponentInUse("component release record is unsafe")
            if work.is_file() and work.suffix == ".json":
                try:
                    record = json.loads(read_bounded_bytes(work, max_bytes=4 * 1024 * 1024))
                    owner = record["component_id"]
                    operation_id = record["operation_id"]
                    phase = record["phase"]
                    if (record["schema_version"] != 1 or _COMPONENT.fullmatch(owner) is None
                            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", operation_id) is None
                            or work.name != operation_id + ".json"):
                        raise ValueError("release identity differs")
                except (KeyError, TypeError, ValueError) as exc:
                    raise NativeComponentInUse("component release needs recovery") from exc
                pack_quarantines.add(operation_id + ".quarantine")
                if owner == component_id and phase not in {"completed", "rolled_back"}:
                    raise NativeComponentInUse("Component release needs recovery before loading this engine")
        for work in releases:
            if work.is_file() and work.suffix == ".json":
                continue
            if work.name in pack_quarantines:
                continue
            _directory(work)
            marker = work / ".native-component-id"
            # New staging names publish ownership in the mkdir itself.
            candidate, separator, release_id = work.name.rpartition("--")
            owner = candidate if (separator and _COMPONENT.fullmatch(candidate)
                                  and re.fullmatch(r"release-[0-9a-f]{32}", release_id)) else None
            # Legacy/unknown staging still needs its explicit marker.
            if owner is None and not marker.is_symlink() and marker.is_file():
                try:
                    owner = read_bounded_bytes(marker, max_bytes=256).decode("ascii")
                except UnicodeError:
                    pass
            if owner is None or _COMPONENT.fullmatch(owner) is None or owner == component_id:
                raise NativeComponentInUse("Native component release needs recovery before loading or changing this engine")


def _sync(directory):
    if os.name != "nt":
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def claim_native_runtime_use(value, verify_identity):
    """Verify the runtime again under the same fence used for tree mutation."""
    value = validate_native_runtime_use(value)
    with _use_lock(value["install_root"], value["component_id"], existing=True) as directory:
        assert_no_pending_native_maintenance(value["install_root"], value["component_id"])
        try:
            directory.mkdir(exist_ok=True, mode=0o700)
        except FileNotFoundError as error:  # Moved away after this lock file was opened (Source350a).
            raise NativeComponentInUse(_GONE) from error
        path = directory / (value["claim_id"] + ".json")
        if path.exists() or path.is_symlink():
            # The caller already resolved and compared the current qualified
            # identity. This exact continuous hold excludes supported writers;
            # validate it, without repeating the entire tree hash under locks.
            _exact_claim(path, value)
            return
        if verify_identity() != value["runtime_identity_sha256"]:
            raise NativeComponentInUse("native runtime changed before taking ownership; review the load again")
        if len(list(islice(directory.iterdir(), 256))) >= 256:
            raise NativeComponentInUse("native runtime use count reached its limit; clean up owned routes first")
        # The fleet saves the claim identity before this write and before spawn.
        # Interrupted writes can therefore be removed by that exact owner's
        # proven stop, while any residue still blocks destructive maintenance.
        temporary = directory / (value["claim_id"] + ".tmp")
        with temporary.open("xb") as stream:
            stream.write(_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        for parent in (directory, directory.parent, directory.parent.parent, Path(value["install_root"])):
            _sync(parent)


def release_native_runtime_use(value):
    """Call only after the saved owner's process/resource cleanup is proven."""
    if value is None:
        return
    value = validate_native_runtime_use(value)
    with native_runtime_use_guard(value, require_present=False):
        release_native_runtime_use_locked(value)


def release_native_runtime_use_locked(value):
    """Exact cleanup helper; caller holds native_runtime_use_guard throughout stop."""
    if value is None:
        return
    value = validate_native_runtime_use(value)
    directory = Path(value["install_root"]) / ".component-runtime-use" / value["component_id"] / "uses"
    if not directory.exists():
        return
    path = directory / (value["claim_id"] + ".json")
    if path.exists() or path.is_symlink():
        _exact_claim(path, value)
        path.unlink()
    temporary = directory / (value["claim_id"] + ".tmp")
    if temporary.exists() or temporary.is_symlink():
        if temporary.is_symlink() or not temporary.is_file():
            raise NativeComponentInUse("interrupted runtime claim is not a regular file")
        temporary.unlink()
    _sync(directory)


@contextmanager
def native_runtime_use_guard(value, *, require_present=True):
    """Serialize spawn/binding with cleanup, allowing bounded cleanup contention."""
    if value is None:
        yield
        return
    value = validate_native_runtime_use(value)
    root = Path(value["install_root"])
    if not require_present and not root.exists() and not root.is_symlink():
        # Source350a: no runtime folder holds no claim to clean up, and claims never recreate it; nothing is made here.
        yield
        return
    with _use_lock(value["install_root"], value["component_id"],
                   wait_seconds=0 if require_present else _CLEANUP_WAIT_SECONDS, existing=True) as directory:
        path = directory / (value["claim_id"] + ".json")
        if require_present or path.exists() or path.is_symlink():
            _exact_claim(path, value)
        yield


@contextmanager
def native_component_mutation_guard(install_root, component_id, *, transaction_id=None, allow_releases=False, allow_pending=False):
    try:
        with _use_lock(install_root, component_id) as directory:
            if directory.exists() and next(directory.iterdir(), None) is not None:
                raise NativeComponentInUse(
                    f"Native component {component_id} is in use or awaiting exact cleanup; "
                    "release its model routes before updating or removing it"
                )
            if not allow_pending:
                assert_no_pending_native_maintenance(install_root, component_id,
                                                     transaction_id=transaction_id, allow_releases=allow_releases)
            yield
    except ComponentExecutionLockBusy as error:
        if component_id == 'tts.audiocpp':
            raise NativeComponentInUse(
                'audio.cpp is busy. Stop any Drama workers before updating or removing it, '
                'or wait for ongoing maintenance to finish.') from error
        raise
