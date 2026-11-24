"""Phase 6.11 — OpenTelemetry GenAI semconv (house-style inline emitter).

Emits `gen_ai.*` spans per tool call / per LLM call without depending on
the opentelemetry SDK. The JSON shape deliberately matches the OpenTelemetry
GenAI semantic conventions (gen_ai.system, gen_ai.request.model,
gen_ai.usage.input_tokens, gen_ai.usage.output_tokens, etc.) so if a user
later installs opentelemetry-api and routes spans to Langfuse / Phoenix /
OTLP, the attribute names already align and the upgrade is a shim.

Default sink: JSONL file at <repo>/telemetry/spans.jsonl (one span per line).
Override with TQ_TELEMETRY_PATH env var. Set TQ_TELEMETRY_DISABLED=1 to
suppress emission entirely.

Disabled by default in production code paths until wired — the module is
importable and the Span context manager is safe to invoke even when
disabled (it becomes a no-op that still returns a usable span object).
"""
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path

log = logging.getLogger("bridge.agent_telemetry")

_DEFAULT_DIR = Path(__file__).resolve().parent.parent / "telemetry"
_DEFAULT_PATH = _DEFAULT_DIR / "spans.jsonl"
# Phase 8.1: rotation cap env-backed. Default 10 MiB; high-volume
# deployments can set TQ_TELEMETRY_MAX_BYTES to bump the rotation point.
_MAX_BYTES = int(os.environ.get("TQ_TELEMETRY_MAX_BYTES", str(10 * 1024 * 1024)))

_lock = threading.Lock()
_path_cache = None


def _resolve_path():
    """Resolve the current span-file path, honoring env override each call
    so tests and operators can change it without restarting the process."""
    override = os.environ.get("TQ_TELEMETRY_PATH")
    if override:
        return Path(override)
    return _DEFAULT_PATH


def _enabled():
    return os.environ.get("TQ_TELEMETRY_DISABLED", "").lower() not in ("1", "true", "yes")


def _rotate_if_large(path):
    """If the current span file exceeds _MAX_BYTES, rotate to a .1 backup.
    Kept trivial (no multi-file ring) — OTel exporters are the real home
    for long-horizon retention; this file is a working buffer."""
    try:
        if path.exists() and path.stat().st_size > _MAX_BYTES:
            backup = path.with_suffix(path.suffix + ".1")
            if backup.exists():
                backup.unlink()
            path.rename(backup)
    except OSError as e:
        log.debug("telemetry rotate failed: %s", e)


def emit(span):
    """Write a completed span dict to the sink. Best-effort; never raises
    into the caller — telemetry must not break the code it instruments."""
    if not _enabled():
        return
    try:
        path = _resolve_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            _rotate_if_large(path)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(span, default=str) + "\n")
    except (OSError, TypeError, ValueError) as e:
        log.debug("telemetry emit failed: %s", e)
    # Wave 1 F3 shadow publish — fire-and-forget. Must complete in <100µs
    # and must never hold the telemetry lock. ``bus.publish`` is
    # non-blocking (put_nowait) so this contract is satisfied by F3's
    # own design.
    try:
        from shared.event_bus import get_bus
        from shared.schemas import SpanEmittedEvent
        get_bus().publish(SpanEmittedEvent(
            source="telemetry",
            span_name=str(span.get("name", "")),
            duration_ms=float(span.get("duration_ms", 0.0) or 0.0),
            error=bool(span.get("error")),
        ))
    except Exception as _e:  # noqa: BLE001 — event bus is best-effort; any sink failure must not break telemetry emit
        log.debug("F3 span_emitted shadow publish failed: %s", _e)


class Span:
    """Minimal span object.

    Use as context manager:

        with Span("tool.call", attrs={"gen_ai.operation.name": "tool_call"}) as s:
            s.set("gen_ai.tool.name", name)
            ...

    Attributes can be set before or during the span; they're flushed to
    the sink on __exit__ with start/end timestamps and span_id. Exceptions
    inside the context get their repr captured under 'error' and are
    re-raised.
    """
    __slots__ = ("name", "attrs", "span_id", "trace_id", "start",
                 "_parent", "_span_ctx_token")

    def __init__(self, name, attrs=None, parent=None):
        self.name = name
        self.attrs = dict(attrs or {})
        self.span_id = uuid.uuid4().hex[:16]
        self.trace_id = (parent.trace_id if parent else uuid.uuid4().hex)
        self._parent = parent.span_id if parent else None
        self.start = None
        self._span_ctx_token = None

    def set(self, key, value):
        """Add / update an attribute on the span."""
        self.attrs[key] = value
        return self

    def __enter__(self):
        self.start = time.perf_counter()
        self.attrs.setdefault("start_time", time.time())
        # Wave 1 F2: Span owns span identity; the ``span_parent_id``
        # contextvar is what crosses ThreadPoolExecutor boundaries
        # (Spans themselves don't travel). Set it on enter so any
        # nested Span opened inside — including on child threads via
        # copy_context — picks this as its parent. Reset on exit.
        try:
            from agent.agent_context import set_span_parent_id
            self._span_ctx_token = set_span_parent_id(self.span_id)
        except ImportError:  # pragma: no cover — context import is internal
            self._span_ctx_token = None
        return self

    def __exit__(self, exc_type, exc, tb):
        duration_ms = (time.perf_counter() - self.start) * 1000 if self.start else 0
        record = {
            "span_id": self.span_id,
            "trace_id": self.trace_id,
            "parent_span_id": self._parent,
            "name": self.name,
            "duration_ms": round(duration_ms, 3),
            "end_time": time.time(),
            **self.attrs,
        }
        if exc_type is not None:
            record["error"] = repr(exc) if exc is not None else exc_type.__name__
            record["error_type"] = exc_type.__name__
        emit(record)
        # Wave 1 F2: restore the parent's span_parent_id contextvar so
        # sibling spans see the right parent.
        if self._span_ctx_token is not None:
            try:
                from agent.agent_context import reset_span_parent_id
                reset_span_parent_id(self._span_ctx_token)
            except (ImportError, ValueError):  # pragma: no cover
                pass
            self._span_ctx_token = None
        return False  # never suppress


def tool_call_span(tool_name, tool_args, model_id=None, engine=None):
    """Factory for a tool-call span carrying the standard gen_ai.* attrs.

    Values that are None are omitted from the emitted record. Tool args
    are NOT included verbatim to keep the sink small and to avoid leaking
    sensitive values (paths, credentials); a cheap int `gen_ai.tool.arg_count`
    is emitted instead. Callers can opt into full-arg emission by setting
    'gen_ai.tool.args' on the returned span before __exit__.
    """
    attrs = {
        "gen_ai.system": "tq-bridge",
        "gen_ai.operation.name": "tool_call",
        "gen_ai.tool.name": tool_name,
        "gen_ai.tool.arg_count": len(tool_args or {}),
    }
    if model_id:
        attrs["gen_ai.request.model"] = model_id
    if engine:
        attrs["gen_ai.request.backend"] = engine
    return Span("tool.call", attrs=attrs)


def chat_completion_span(model_id=None, engine=None, tool_format=None):
    """Factory for a chat-completion span covering one LLM round-trip."""
    attrs = {
        "gen_ai.system": "tq-bridge",
        "gen_ai.operation.name": "chat",
    }
    if model_id:
        attrs["gen_ai.request.model"] = model_id
    if engine:
        attrs["gen_ai.request.backend"] = engine
    if tool_format:
        attrs["gen_ai.request.tool_format"] = tool_format
    return Span("chat.completion", attrs=attrs)
