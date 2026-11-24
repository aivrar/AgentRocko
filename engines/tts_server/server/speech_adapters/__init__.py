"""Per-engine speech adapters for the private TTS worker.

An adapter owns one engine's load, inference and teardown. The worker stays
generic: it resolves the adapter for its model, hands it an ``AdapterContext``
and keeps only shared concerns (resource claims, locking, HTTP).

Engines that predate adapters still run through the worker's legacy dispatch;
``get_adapter`` returns ``None`` for them. New engines must ship as adapters
and name their module in the registry entry's ``adapter`` field.

Placement: a worker may receive several devices. ``AdapterContext.placement``
maps an adapter's declared parts (for example ``backbone``, ``codec``,
``decoder``) to worker-local devices; parts without an entry use the worker's
primary device. Adapters place each part with ``ctx.device_for(part)``.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import logging
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from agent_rocko.tts_engine_registry import TTS_ENGINES


PLACEMENT_ENV = "TTS_WORKER_PLACEMENT"


class AdapterError(RuntimeError):
    """An adapter cannot load or run with the supplied context."""


@dataclass(frozen=True)
class AdapterContext:
    model: str
    device: str
    precision: str | None
    models_dir: Path
    logger: logging.Logger
    resolve_dtype: Callable[[str | None, str], Any]
    resolve_reference_audio: Callable[[str], str | None]
    placement: Mapping[str, str] = field(default_factory=dict)
    # (path, max_seconds) -> (usable path, path is a temporary trimmed copy)
    trim_reference_audio: Callable[[str, float], tuple[str, bool]] | None = None
    cpu_threads: int = 1

    def device_for(self, part: str) -> str:
        return self.placement.get(part, self.device)

    def dtype_for(self, part: str) -> Any:
        return self.resolve_dtype(self.precision, self.device_for(part))

    @contextlib.contextmanager
    def reference_audio(self, params: Mapping[str, Any], *, max_seconds: float = 30.0) -> Iterator[str | None]:
        """Yield the caller's allowed reference audio path (trimmed), or None."""
        value = params.get("voice") or params.get("reference_audio") or ""
        path = self.resolve_reference_audio(value) if value else None
        temporary = None
        if path and self.trim_reference_audio is not None:
            trimmed, was_trimmed = self.trim_reference_audio(path, max_seconds)
            path, temporary = trimmed, (trimmed if was_trimmed else None)
        try:
            yield path
        finally:
            if temporary:
                with contextlib.suppress(OSError):
                    os.unlink(temporary)


class SpeechAdapter(Protocol):
    # Placeable parts, in load order; the first is the primary part.
    parts: tuple[str, ...]

    def load(self, ctx: AdapterContext) -> Any: ...

    def infer(self, ctx: AdapterContext, state: Any, text: str, params: dict) -> tuple:
        """Return ``(float32 mono ndarray, sample_rate)``."""

    def teardown(self, ctx: AdapterContext, state: Any) -> None: ...


def adapter_module(model: str) -> str | None:
    """The registry's ``adapter`` module name, imported lazily per worker."""
    entry = TTS_ENGINES.get(model)
    return None if entry is None else entry.get("adapter")


def has_adapter(model: str) -> bool:
    return adapter_module(model) is not None


def get_adapter(model: str) -> SpeechAdapter | None:
    module_name = adapter_module(model)
    if module_name is None:
        return None
    if not module_name.isidentifier():
        raise AdapterError(f"{model} names an invalid adapter module")
    module = importlib.import_module(f"{__name__}.{module_name}")
    return module.ADAPTER


def get_asr_backend(model: str):
    """The ``ASR`` backend of a registry recognizer hosted by the Whisper worker."""
    entry = TTS_ENGINES.get(model)
    if entry is None or entry.get("asr_backend") is not True:
        return None
    module_name = adapter_module(model)
    if module_name is None or not module_name.isidentifier():
        raise AdapterError(f"{model} names an invalid ASR adapter module")
    return importlib.import_module(f"{__name__}.{module_name}").ASR


def placement_from_environment(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """Read the worker-local part placement chosen by the worker manager."""
    raw = environ.get(PLACEMENT_ENV, "")
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AdapterError("worker placement is not valid JSON") from exc
    if not isinstance(value, dict) or len(value) > 16:
        raise AdapterError("worker placement must be a small part-to-device map")
    placement: dict[str, str] = {}
    for part, device in value.items():
        if not isinstance(part, str) or not part.isidentifier():
            raise AdapterError("worker placement part names must be identifiers")
        if device != "cpu" and not (isinstance(device, str) and device.startswith("cuda:")
                                    and device[5:].isdigit()):
            raise AdapterError("worker placement devices must be cpu or cuda:N")
        placement[part] = device
    return placement


__all__ = [
    "PLACEMENT_ENV",
    "AdapterContext",
    "AdapterError",
    "SpeechAdapter",
    "get_adapter",
    "get_asr_backend",
    "has_adapter",
    "placement_from_environment",
    "adapter_module",
]
