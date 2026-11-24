"""Retry only a worker's explicit refusal before native Speech execution."""
from collections.abc import Callable
import asyncio
import time
from typing import Any


class SpeechResourceWaitError(RuntimeError):
    """Resource/ownership wait ended; synthesis quality retries cannot fix it."""


class SpeechGenerationLimitError(RuntimeError):
    """A confirmed generation reached its hard limit; unchanged retries cannot help."""


def post_with_resource_wait(
    post: Callable[[], Any], *, worker_id: str,
    cancelled: Callable[[], bool], is_current: Callable[[], bool],
) -> Any:
    deadline = None
    delay = 0.25
    while True:
        if cancelled():
            raise SpeechResourceWaitError("Speech cancelled while waiting for resources")
        if not is_current():
            raise SpeechResourceWaitError("Speech worker ownership changed while waiting for resources")
        if deadline is not None and time.monotonic() >= deadline:
            raise SpeechResourceWaitError("Speech resource wait timed out; retry when capacity is available")
        response = post()
        if not _is_resource_refusal(response, worker_id):
            return response
        if deadline is None:
            deadline = time.monotonic() + 30.0
        retry_at = min(deadline, time.monotonic() + delay)
        delay = min(2.0, delay * 2)
        while time.monotonic() < retry_at:
            if cancelled():
                raise SpeechResourceWaitError("Speech cancelled while waiting for resources")
            time.sleep(min(0.05, max(0.0, retry_at - time.monotonic())))


class SpeechResourceDeferredTimeout(SpeechResourceWaitError):
    """Every native response explicitly refused before inference began."""


def confirmed_resource_refusal(response: Any, worker_id: str) -> bool:
    """Exact no-effect proof, independently of whether waiting could help."""
    if response.status_code != 503:
        return False
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return False
    if (not isinstance(detail, dict)
            or detail.get("code") != "speech_resource_deferred"
            or detail.get("native_effect_started") is not False
            or not isinstance(detail.get("reason"), str)
            or not 1 <= len(detail["reason"]) <= 1024):
        return False
    if detail.get("worker_id") != worker_id:
        raise SpeechResourceWaitError("Speech resource refusal belongs to another worker")
    return True


def _is_resource_refusal(response: Any, worker_id: str) -> bool:
    if not confirmed_resource_refusal(response, worker_id):
        return False
    reason = response.json()['detail']['reason']
    return reason.startswith('host_pressure_') or reason == 'broker_busy'


async def async_post_with_resource_wait(post, *, worker_id: str, is_current: Callable[[], bool]) -> Any:
    """Cancellation propagates; the caller retains its original overall deadline."""
    deadline = None
    delay = 0.25
    while True:
        if not is_current():
            raise SpeechResourceWaitError("Speech worker ownership changed while waiting for resources")
        if deadline is not None and time.monotonic() >= deadline:
            raise SpeechResourceDeferredTimeout("Speech resource wait timed out before inference")
        response = await post()
        if not _is_resource_refusal(response, worker_id):
            return response
        if deadline is None:
            deadline = time.monotonic() + 30.0
        await asyncio.sleep(min(delay, max(0.0, deadline - time.monotonic())))
        delay = min(2.0, delay * 2)
