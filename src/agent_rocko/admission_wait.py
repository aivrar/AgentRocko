"""Hold a chat turn the broker refused for lack of free capacity until a release can admit it."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import nullcontext
from typing import Any

from .chat_activity import activity_event
from .global_resource_broker import only_provider_short
from .model_cancellation import raise_model_cancellation
from .model_provider import CancellationSignal, ModelProviderError, ModelStreamEvent

_TICK_SECONDS = 0.25  # How soon Stop ends a wait.
_RETRY_SECONDS = 5.0  # Only a fallback, for leases that end without a release on this broker.


def _curable(broker: Any, request: Any, reason: str | None) -> bool:
    # A chat past its guaranteed room stays in line while the host is under pressure.
    return (reason is not None and reason.startswith(("insufficient_resources", "host_pressure_"))
            and broker.can_ever_admit(request))


def _next_release(broker: Any, seen: int, cancellation: CancellationSignal) -> int:
    retry_at = time.monotonic() + _RETRY_SECONDS
    while True:
        if cancellation.is_set():
            raise_model_cancellation(cancellation)
        current = broker.wait_for_release(seen, _TICK_SECONDS)
        if cancellation.is_set():
            raise_model_cancellation(cancellation)
        if current != seen or time.monotonic() >= retry_at:
            return current


def admit_when_free(
    broker: Any,
    request: Any,
    attempt: Callable[[int], Any],
    *,
    denial: Callable[[Any], str | None],
    now_ns: int,
    clock_ns: Callable[[], int],
    cancellation: CancellationSignal | None,
    on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    while_waiting: Callable[[], Any] = nullcontext,
) -> Any:
    """Repeat attempt(now_ns) until it admits or is refused for a reason waiting cannot cure.

    A refused admission writes nothing, so repeating it is safe, and a lease starts at the last now_ns.
    denial(result) gives the broker's reason, None once admitted. With no cancellation there is no way
    to end a wait, so the first answer stands.

    A wait has no clock of its own. It ends with a release, Stop, shutdown or a deadline on the signal.
    A holder that dies stops renewing, and each attempt expires its lease.
    """

    def show(status: str, label: str) -> None:
        if on_stream_event is not None:
            on_stream_event(activity_event("resource-admission", "system", status, label,
                                           details={"stage": "resource_admission"}))

    seen = broker.release_count()
    result = attempt(now_ns)
    reason = denial(result)
    if cancellation is None or not _curable(broker, request, reason):
        return result
    show("waiting", "Waiting for room to start")
    hold_clock = getattr(cancellation, "hold_clock", None)
    resume_clock = None if hold_clock is None else hold_clock()
    try:
        with broker.interactive_waiter(request) as hold_provider, while_waiting():
            while True:
                # A chat that lacks more than a provider slot could not use a freed one, so workers keep it.
                hold_provider(only_provider_short(reason))
                seen = _next_release(broker, seen, cancellation)
                now_ns = max(clock_ns(), now_ns)
                result = attempt(now_ns)
                reason = denial(result)
                if not _curable(broker, request, reason):
                    break
    except ModelProviderError:
        show("cancelled", "Stopped waiting for room to start")
        raise
    finally:
        if resume_clock is not None:
            resume_clock()
    if denial(result) is None:
        show("completed", "Room free")
    else:
        show("failed", "No room to start")
    return result
