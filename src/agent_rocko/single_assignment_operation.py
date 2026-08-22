"""Atomic checkpoint driver for one restartable :class:`FrozenWorkPath`."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable

from .work_path import FrozenWorkPath, WorkPathRejection


@dataclass(frozen=True)
class SingleAssignmentOperation:
    """Thin durable wrapper around the frozen single-assignment state machine."""

    checkpoint_path: Path
    path: FrozenWorkPath

    def __post_init__(self) -> None:
        object.__setattr__(self, "checkpoint_path", Path(self.checkpoint_path))
        if not isinstance(self.path, FrozenWorkPath):
            raise TypeError("path must be a FrozenWorkPath")

    @classmethod
    def create(cls, checkpoint_path: str | Path) -> "SingleAssignmentOperation":
        driver = cls(Path(checkpoint_path), FrozenWorkPath())
        driver._persist()
        return driver

    @classmethod
    def reconstruct(cls, checkpoint_path: str | Path) -> "SingleAssignmentOperation":
        target = Path(checkpoint_path)
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except OSError as exc:
            raise ValueError(f"checkpoint cannot be read: {target}") from exc
        except json.JSONDecodeError as exc:
            raise ValueError("checkpoint is not valid JSON") from exc
        return cls(target, FrozenWorkPath.from_dict(payload))

    def transition(
        self, transition: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> tuple["SingleAssignmentOperation", None] | tuple[None, WorkPathRejection]:
        """Apply a path transition and atomically persist every success."""
        result = transition(self.path, *args, **kwargs)
        next_path, rejection = result
        if rejection is not None:
            return None, rejection
        assert isinstance(next_path, FrozenWorkPath)
        next_driver = type(self)(self.checkpoint_path, next_path)
        next_driver._persist()
        return next_driver, None

    def _persist(self) -> None:
        """Write one complete path checkpoint with replace-based atomicity."""
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(
            self.path.to_dict(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        with NamedTemporaryFile(
            mode="wb", dir=self.checkpoint_path.parent,
            prefix=f".{self.checkpoint_path.name}.", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.replace(temporary, self.checkpoint_path)
            directory_fd = os.open(self.checkpoint_path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if temporary.exists():
                temporary.unlink()


__all__ = ["SingleAssignmentOperation"]
