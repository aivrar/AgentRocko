"""Bound retries of optional quote memory; exact checkpoints stay authoritative."""
from collections import OrderedDict
from dataclasses import dataclass
import threading
import time


@dataclass
class _Attempt:
    session_id: str
    route_key: tuple
    failures: int = 0
    retry_at: float = 0
    notice_sent: bool = False


class OptionalSummaryRetry:
    """Small process-local cache; restart, success or a new route resets it."""

    def __init__(self, *, clock=time.monotonic):
        self._clock = clock
        self._sessions = OrderedDict()
        self._lock = threading.Lock()

    def begin(self, session_id, route_key):
        """Return an attempt, or None and whether this skip needs one notice."""
        with self._lock:
            current = self._sessions.pop(session_id, None)
            now = self._clock()
            if (current is None or current.route_key != route_key
                    or (current.retry_at and now >= current.retry_at)):
                current = _Attempt(session_id, route_key)
            self._sessions[session_id] = current
            while len(self._sessions) > 256:
                self._sessions.popitem(last=False)
            if current.retry_at:
                notify = not current.notice_sent
                current.notice_sent = True
                return None, notify
            return current, False

    def succeeded(self, attempt):
        with self._lock:
            if self._sessions.get(attempt.session_id) is attempt:
                del self._sessions[attempt.session_id]

    def failed(self, attempt):
        with self._lock:
            if self._sessions.get(attempt.session_id) is attempt:
                attempt.failures += 1
                if attempt.failures >= 2 and not attempt.retry_at:
                    attempt.retry_at = self._clock() + 30 * 60
