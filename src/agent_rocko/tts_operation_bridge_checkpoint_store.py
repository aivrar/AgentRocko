"""Bounded, decode-only durable checkpoints for the TTS operation bridge."""
from __future__ import annotations

import base64
from collections.abc import Mapping
import errno
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

from .tts_operation_bridge import TtsOperationBridgeCommand, TtsOperationBridgeResult

CHECKPOINT_SCHEMA_VERSION = 1
MAX_CHECKPOINT_COLLECTION = 256
MAX_CHECKPOINT_DEPTH = 64
_BYTES_KEY = "__tts_checkpoint_bytes__"


class TtsOperationBridgeCheckpointError(ValueError):
    """Raised when a checkpoint is invalid or cannot be persisted."""


class TtsOperationBridgeCheckpointStore:
    """Persist one bridge projection without invoking any bridge or transport."""

    def __init__(self, path: str | os.PathLike[str], max_bytes: int):
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        self.path = Path(path)
        self.max_bytes = max_bytes

    def save(self, projection: TtsOperationBridgeCommand | TtsOperationBridgeResult) -> None:
        kind = _kind_for(projection)
        try:
            payload = _encode(projection.to_dict())
            record = {"projection": payload, "record_kind": kind, "schema_version": CHECKPOINT_SCHEMA_VERSION}
            encoded = json.dumps(record, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        except TtsOperationBridgeCheckpointError:
            raise
        except (RecursionError, TypeError, ValueError) as exc:
            raise TtsOperationBridgeCheckpointError(f"invalid checkpoint projection: {exc}") from exc
        if len(encoded) > self.max_bytes:
            raise TtsOperationBridgeCheckpointError("checkpoint exceeds max_bytes")
        parent = self.path.parent
        temp_name: str | None = None
        try:
            fd, temp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=parent)
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.path)
            temp_name = None
            _fsync_directory(parent)
        except (OSError, ValueError) as exc:
            raise TtsOperationBridgeCheckpointError(f"checkpoint write failed: {exc}") from exc
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass

    save_checkpoint = save

    def load(self) -> TtsOperationBridgeCommand | TtsOperationBridgeResult | None:
        try:
            path_stat = self.path.stat(follow_symlinks=False)
        except FileNotFoundError:
            return None
        try:
            if not stat.S_ISREG(path_stat.st_mode):
                raise TtsOperationBridgeCheckpointError("checkpoint is not a regular file")
            flags = os.O_RDONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(self.path, flags)
            with os.fdopen(fd, "rb") as stream:
                opened_stat = os.fstat(stream.fileno())
                if (opened_stat.st_dev, opened_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino):
                    raise TtsOperationBridgeCheckpointError("checkpoint changed while opening")
                if not stat.S_ISREG(opened_stat.st_mode):
                    raise TtsOperationBridgeCheckpointError("checkpoint is not a regular file")
                raw = stream.read(self.max_bytes + 1)
            if len(raw) > self.max_bytes:
                raise TtsOperationBridgeCheckpointError("checkpoint exceeds max_bytes")
            text = raw.decode("utf-8")
            value = json.loads(text, object_pairs_hook=_strict_pairs)
            _validate_json_depth(value)
            return _decode_record(value)
        except TtsOperationBridgeCheckpointError:
            raise
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError, TypeError, ValueError) as exc:
            raise TtsOperationBridgeCheckpointError(f"invalid checkpoint: {exc}") from exc

    load_checkpoint = load

    def save_command(self, command: TtsOperationBridgeCommand) -> None:
        self._require(command, TtsOperationBridgeCommand)
        self.save(command)

    def save_result(self, result: TtsOperationBridgeResult) -> None:
        self._require(result, TtsOperationBridgeResult)
        self.save(result)

    def load_command(self) -> TtsOperationBridgeCommand | None:
        value = self.load()
        if value is not None and not isinstance(value, TtsOperationBridgeCommand):
            raise TtsOperationBridgeCheckpointError("checkpoint record is not a command")
        return value

    def load_result(self) -> TtsOperationBridgeResult | None:
        value = self.load()
        if value is not None and not isinstance(value, TtsOperationBridgeResult):
            raise TtsOperationBridgeCheckpointError("checkpoint record is not a result")
        return value

    @staticmethod
    def _require(value: Any, expected: type) -> None:
        if not isinstance(value, expected):
            raise TypeError(f"expected {expected.__name__}")


def _kind_for(value: Any) -> str:
    if isinstance(value, TtsOperationBridgeCommand):
        return "command"
    if isinstance(value, TtsOperationBridgeResult):
        return "result"
    raise TypeError("projection must be a TtsOperationBridgeCommand or TtsOperationBridgeResult")


def _encode(value: Any, depth: int = 0) -> Any:
    if depth > MAX_CHECKPOINT_DEPTH:
        raise TtsOperationBridgeCheckpointError("checkpoint exceeds maximum depth")
    if isinstance(value, bytes):
        return {_BYTES_KEY: base64.b64encode(value).decode("ascii")}
    if isinstance(value, Mapping):
        if len(value) > MAX_CHECKPOINT_COLLECTION:
            raise TtsOperationBridgeCheckpointError("checkpoint collection is too large")
        if any(type(key) is not str for key in value):
            raise TtsOperationBridgeCheckpointError("checkpoint mappings require string keys")
        return {key: _encode(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_CHECKPOINT_COLLECTION:
            raise TtsOperationBridgeCheckpointError("checkpoint collection is too large")
        return [_encode(item, depth + 1) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TtsOperationBridgeCheckpointError(
        f"unsupported checkpoint value: {type(value).__name__}"
    )


def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TtsOperationBridgeCheckpointError(f"duplicate JSON key: {key}")
        result[key] = value
    if len(result) > MAX_CHECKPOINT_COLLECTION:
        raise TtsOperationBridgeCheckpointError("checkpoint object is too large")
    return result


def _validate_json_depth(value: Any) -> None:
    """Reject deeply nested input without recursively walking it in Python."""
    stack = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > MAX_CHECKPOINT_DEPTH:
            raise TtsOperationBridgeCheckpointError("checkpoint exceeds maximum depth")
        if isinstance(current, dict):
            stack.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)


def _decode_record(value: Any) -> Any:
    if not isinstance(value, dict) or set(value) != {"schema_version", "record_kind", "projection"}:
        raise TtsOperationBridgeCheckpointError("checkpoint has incorrect fields")
    if type(value["schema_version"]) is not int or value["schema_version"] != CHECKPOINT_SCHEMA_VERSION:
        raise TtsOperationBridgeCheckpointError("unsupported checkpoint schema")
    kind = value["record_kind"]
    projection = value["projection"]
    if type(kind) is not str or kind not in {"command", "result"} or not isinstance(projection, dict):
        raise TtsOperationBridgeCheckpointError("unsupported checkpoint record kind")
    expected = _COMMAND_FIELDS if kind == "command" else _RESULT_FIELDS
    if set(projection) != expected:
        raise TtsOperationBridgeCheckpointError("projection has missing or unknown fields")
    try:
        decoded = _decode_untyped(
            projection, decode_checkpoint_bytes=(kind == "command")
        )
        if kind == "command":
            return TtsOperationBridgeCommand.from_dict(decoded)
        return TtsOperationBridgeResult.from_dict(decoded)
    except (KeyError, TypeError, ValueError) as exc:
        raise TtsOperationBridgeCheckpointError("invalid projection") from exc


def _decode_untyped(value: Any, *, decode_checkpoint_bytes: bool = True) -> Any:
    """Decode an ``Any`` payload without losing nested tagged bytes."""
    if isinstance(value, dict):
        if decode_checkpoint_bytes and set(value) == {_BYTES_KEY}:
            encoded = value[_BYTES_KEY]
            if type(encoded) is not str:
                raise TtsOperationBridgeCheckpointError("invalid binary projection")
            try:
                return base64.b64decode(encoded, validate=True)
            except (ValueError, base64.binascii.Error) as exc:
                raise TtsOperationBridgeCheckpointError("invalid binary projection") from exc
        if len(value) > MAX_CHECKPOINT_COLLECTION:
            raise TtsOperationBridgeCheckpointError("checkpoint object is too large")
        return {
            key: _decode_untyped(
                item, decode_checkpoint_bytes=decode_checkpoint_bytes
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        if len(value) > MAX_CHECKPOINT_COLLECTION:
            raise TtsOperationBridgeCheckpointError("checkpoint collection is too large")
        return [
            _decode_untyped(item, decode_checkpoint_bytes=decode_checkpoint_bytes)
            for item in value
        ]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TtsOperationBridgeCheckpointError("invalid untyped projection")


_COMMAND_FIELDS = frozenset(
    {"request", "operation_state", "connection_snapshot", "connection_event", "operation_event", "completion_receipt"}
)
_RESULT_FIELDS = frozenset(
    {"accepted", "dispatch_outcome", "operation_state", "connection_update", "operation_rejection"}
)


def _fsync_directory(parent: Path) -> None:
    """Durably record a completed replacement when the platform permits it."""
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    try:
        directory_fd = os.open(parent, flags)
    except OSError as exc:
        if (os.name == "nt" and exc.errno == errno.EACCES) or exc.errno in _UNSUPPORTED_DIRECTORY_FSYNC_ERRORS:
            return
        raise
    try:
        try:
            os.fsync(directory_fd)
        except OSError as exc:
            if exc.errno not in _UNSUPPORTED_DIRECTORY_FSYNC_ERRORS:
                raise
    finally:
        os.close(directory_fd)


_UNSUPPORTED_DIRECTORY_FSYNC_ERRORS = frozenset(
    error for error in (errno.EINVAL, getattr(errno, "ENOTSUP", None), getattr(errno, "EOPNOTSUPP", None)) if error is not None
)


def save_tts_operation_bridge_checkpoint(store: TtsOperationBridgeCheckpointStore, projection: Any) -> None:
    store.save(projection)


def load_tts_operation_bridge_checkpoint(store: TtsOperationBridgeCheckpointStore) -> Any:
    return store.load()


__all__ = ["CHECKPOINT_SCHEMA_VERSION", "TtsOperationBridgeCheckpointError", "TtsOperationBridgeCheckpointStore", "save_tts_operation_bridge_checkpoint", "load_tts_operation_bridge_checkpoint"]
