"""Durable, bounded checkpoints for the real listener authority state."""

from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
from collections.abc import Mapping
from typing import Any

from .internal_listener_authority import (
    InternalListenerAuthorityState,
    ListenerLease,
    ListenerReservation,
    ReadyEvidence,
)

SCHEMA_VERSION = 1
MAX_RESERVATIONS = 100_000
MAX_GENERATION_ENTRIES = 100_000


class CheckpointError(Exception):
    """Base error for checkpoint validation and I/O failures."""


class UnsupportedSchemaVersionError(CheckpointError):
    pass


class DuplicateLeaseError(CheckpointError):
    pass


class DuplicateIdentityError(CheckpointError):
    pass


class CollectionBoundsError(CheckpointError):
    pass


class MissingCheckpointError(CheckpointError):
    pass


class OversizedCheckpointError(CheckpointError):
    pass


class CorruptCheckpointError(CheckpointError):
    pass


def _fields(value: Any, required: set[str], where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CheckpointError(f"{where} must be an object")
    actual = set(value)
    if actual != required:
        missing, unknown = required - actual, actual - required
        details = []
        if missing:
            details.append("missing " + ", ".join(sorted(missing)))
        if unknown:
            details.append("unknown " + ", ".join(sorted(unknown)))
        raise CheckpointError(f"{where} has " + "; ".join(details) + " fields")
    return value


def _positive_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise CheckpointError(f"{where} must be a positive integer")
    return value


def _non_negative_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CheckpointError(f"{where} must be a non-negative integer")
    return value


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise CheckpointError(f"{where} must be a non-empty string")
    return value


def _identity(lease: ListenerLease) -> tuple[str, str, str]:
    return (lease.service_id, lease.instance_id, lease.capability_id)


def _encode_evidence(evidence: ReadyEvidence | None) -> dict[str, Any] | None:
    if evidence is None:
        return None
    return {"lease_id": evidence.lease_id, "generation": evidence.generation,
            "observed_at": evidence.observed_at, "ready": evidence.ready}


def encode_checkpoint(state: InternalListenerAuthorityState) -> dict[str, Any]:
    """Encode every real reservation, lease, holder, and generation floor."""
    if not isinstance(state, InternalListenerAuthorityState):
        raise TypeError("state must be an InternalListenerAuthorityState")
    return {
        "schema_version": SCHEMA_VERSION,
        "last_now": state.last_now,
        "reservations": [
            {"lease_id": record.lease_id, "holder_id": record.holder_id,
             "lease": record.lease.as_dict(), "status": record.status,
             "ready_evidence": _encode_evidence(record.ready_evidence)}
            for _, record in sorted(state.reservations.items())
        ],
        "generations": [
            {"service_id": key[0], "instance_id": key[1],
             "capability_id": key[2], "generation": generation}
            for key, generation in sorted(state.generations.items())
        ],
    }


def _decode_evidence(value: Any, index: int) -> ReadyEvidence | None:
    if value is None:
        return None
    raw = _fields(value, {"lease_id", "generation", "observed_at", "ready"},
                  f"reservation {index}.ready_evidence")
    if not isinstance(raw["ready"], bool):
        raise CheckpointError(f"reservation {index}.ready_evidence.ready must be boolean")
    try:
        return ReadyEvidence(_text(raw["lease_id"], "evidence lease_id"),
                             _positive_int(raw["generation"], "evidence generation"),
                             _positive_int(raw["observed_at"], "evidence observed_at"), raw["ready"])
    except (TypeError, ValueError) as exc:
        raise CheckpointError(f"invalid reservation {index} ready evidence: {exc}") from exc


def decode_checkpoint(payload: dict[str, Any]) -> InternalListenerAuthorityState:
    """Strictly decode a checkpoint into the real immutable authority state."""
    raw = _fields(payload, {"schema_version", "last_now", "reservations", "generations"}, "checkpoint")
    if isinstance(raw["schema_version"], bool) or not isinstance(raw["schema_version"], int):
        raise CheckpointError("schema_version must be an integer")
    if raw["schema_version"] != SCHEMA_VERSION:
        raise UnsupportedSchemaVersionError(f"unsupported schema version: {raw['schema_version']}")
    last_now = _non_negative_int(raw["last_now"], "last_now")
    if not isinstance(raw["reservations"], list):
        raise CheckpointError("reservations must be a list")
    if len(raw["reservations"]) > MAX_RESERVATIONS:
        raise CollectionBoundsError("reservation count exceeds maximum")
    if not isinstance(raw["generations"], list):
        raise CheckpointError("generations must be a list")
    if len(raw["generations"]) > MAX_GENERATION_ENTRIES:
        raise CollectionBoundsError("generation count exceeds maximum")

    reservations: dict[str, ListenerReservation] = {}
    identities: set[tuple[str, str, str, int]] = set()
    for index, value in enumerate(raw["reservations"]):
        item = _fields(value, {"lease_id", "holder_id", "lease", "status", "ready_evidence"}, f"reservation {index}")
        lease_id, holder_id = _text(item["lease_id"], "lease_id"), _text(item["holder_id"], "holder_id")
        if lease_id in reservations:
            raise DuplicateLeaseError(f"duplicate lease identifier: {lease_id!r}")
        if not isinstance(item["lease"], Mapping):
            raise CheckpointError(f"reservation {index}.lease must be an object")
        try:
            lease = ListenerLease.from_dict(dict(item["lease"]))
            evidence = _decode_evidence(item["ready_evidence"], index)
            record = ListenerReservation(lease_id, holder_id, lease, item["status"], evidence)
        except (TypeError, ValueError) as exc:
            raise CheckpointError(f"invalid reservation {index}: {exc}") from exc
        # Reservations retain released history and may serve the same
        # capability concurrently on distinct ports. Identity includes the
        # exact generation, while the shared generation floor stays separate.
        identity = (*_identity(lease), lease.generation)
        if identity in identities:
            raise DuplicateIdentityError(f"duplicate listener identity: {identity!r}")
        identities.add(identity)
        reservations[lease_id] = record

    generations: dict[tuple[str, str, str], int] = {}
    for index, value in enumerate(raw["generations"]):
        item = _fields(value, {"service_id", "instance_id", "capability_id", "generation"}, f"generation {index}")
        key = (_text(item["service_id"], "generation service_id"),
               _text(item["instance_id"], "generation instance_id"),
               _text(item["capability_id"], "generation capability_id"))
        if key in generations:
            raise DuplicateIdentityError(f"duplicate generation identity: {key!r}")
        generations[key] = _positive_int(item["generation"], "generation")
    try:
        return InternalListenerAuthorityState(reservations, generations, last_now)
    except (TypeError, ValueError) as exc:
        raise CheckpointError(f"invalid authority state: {exc}") from exc


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CorruptCheckpointError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def _read_bounded(path: str, max_bytes: int) -> bytes:
    """Read at most max_bytes plus one sentinel and reject replacement races."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        raise MissingCheckpointError(f"checkpoint file not found: {path}") from None
    except OSError as exc:
        raise CorruptCheckpointError(f"cannot open checkpoint file: {exc}") from exc
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise CorruptCheckpointError("checkpoint is not a regular file")
        if before.st_size > max_bytes:
            raise OversizedCheckpointError("checkpoint file exceeds maximum")
        chunks, remaining = [], max_bytes + 1
        while remaining:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        after = os.fstat(fd)
        if len(data) > max_bytes or after.st_size > max_bytes:
            raise OversizedCheckpointError("checkpoint file exceeds maximum")
        try:
            named = os.stat(path)
        except FileNotFoundError as exc:
            raise CorruptCheckpointError("checkpoint replaced while reading") from exc
        if (named.st_dev, named.st_ino) != (after.st_dev, after.st_ino):
            raise CorruptCheckpointError("checkpoint replaced while reading")
        return data
    except OSError as exc:
        raise CorruptCheckpointError(f"cannot read checkpoint file: {exc}") from exc
    finally:
        os.close(fd)


def load_checkpoint(path: str, max_bytes: int = 64 * 1024 * 1024) -> InternalListenerAuthorityState:
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    data = _read_bounded(path, max_bytes)
    if not data.strip():
        raise CorruptCheckpointError("checkpoint file is empty")
    try:
        payload = json.loads(data.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CorruptCheckpointError(f"checkpoint is not valid JSON: {exc}") from exc
    try:
        return decode_checkpoint(payload)
    except CheckpointError as exc:
        raise CorruptCheckpointError(str(exc)) from exc


def _fsync_directory(directory: str) -> None:
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError as exc:
        unsupported = {errno.EINVAL, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}
        if exc.errno not in unsupported:
            raise
    finally:
        os.close(fd)


def store_checkpoint(state: InternalListenerAuthorityState, path: str, fsync: bool = True,
                     fsync_directory: bool = True) -> None:
    payload = encode_checkpoint(state)
    data = (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    directory = os.path.dirname(os.path.abspath(path))
    fd: int | None = None
    temporary: str | None = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".checkpoint-", suffix=".tmp", dir=directory)
        with os.fdopen(fd, "wb") as handle:
            fd = None
            handle.write(data)
            handle.flush()
            if fsync:
                os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
        if fsync_directory:
            _fsync_directory(directory)
    finally:
        if fd is not None:
            os.close(fd)
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def restore_authority_state(state: InternalListenerAuthorityState,
                            recovery_now: int) -> InternalListenerAuthorityState:
    """Restart at recovery_now with only live reservations demoted to reserved."""
    if not isinstance(state, InternalListenerAuthorityState):
        raise TypeError("state must be an InternalListenerAuthorityState")
    if (isinstance(recovery_now, bool) or not isinstance(recovery_now, int)
            or recovery_now < 0):
        raise ValueError("recovery_now must be a non-negative integer")
    if recovery_now < state.last_now:
        raise ValueError("recovery_now must be no earlier than state.last_now")
    retained = {
        lease_id: ListenerReservation(record.lease_id, record.holder_id, record.lease,
                                      "reserved", None)
        for lease_id, record in state.reservations.items()
        if record.status != "released" and record.lease.expiry > recovery_now
    }
    return InternalListenerAuthorityState(retained, dict(state.generations), recovery_now)
