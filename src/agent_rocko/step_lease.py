"""Source307b: a running step's resource lease grows with its deadline.

A step's lease is sized when its round is prepared. When the step's deadline later moves (its workflow was paused, or
it is extended while it progresses), the lease is renewed to the new deadline plus a minute to close before the new
deadline is used. Paused time counts against no limit, so a long pause doesn't cut a step short. A renewal the broker
refuses (fenced, expired, no longer active) leaves the step only as far as its current lease reaches: it fails closed.
"""
from __future__ import annotations

import contextvars
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable

LEASE_CLOSE_NS = 60 * 1_000_000_000
_CURRENT: contextvars.ContextVar["StepLease | None"] = contextvars.ContextVar("step_lease", default=None)


def _wall_ns() -> int:
    return time.time_ns()  # looked up at each call, not bound when this module is first imported


class StepLease:
    """One step's lease: how far it reaches, and renewing it to cover a later end."""

    def __init__(self, broker: Any, *, lease_id: str, fencing_token: int, owner_instance_id: str,
                 expires_at_ns: int, clock_ns: Callable[[], int] | None = None) -> None:
        self.broker = broker
        self.lease_id, self.fencing_token, self.owner_instance_id = lease_id, fencing_token, owner_instance_id
        self.expires_at_ns = expires_at_ns
        self.clock_ns = _wall_ns if clock_ns is None else clock_ns
        self.renewals = 0
        self.view_error: str | None = None
        self._lock = threading.Lock()

    @classmethod
    def of(cls, broker: Any, receipt: Any, *, clock_ns: Callable[[], int] | None = None) -> "StepLease":
        return cls(broker, lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                   owner_instance_id=receipt.request.owner_instance_id, expires_at_ns=receipt.expires_at_ns,
                   clock_ns=clock_ns)

    @property
    def close_ns(self) -> int:
        """The latest a step may run on this lease: a minute before it ends."""
        return self.expires_at_ns - LEASE_CLOSE_NS

    def cover(self, end_ns: int) -> int:
        """Make the lease last until end_ns plus a minute, renewing it if it must grow. Returns how far the step may
        now run: end_ns, or, when the broker refused the renewal, what the current lease already covers."""
        from .global_resource_contracts import MAX_RESOURCE_LEASE_DURATION_NS
        with self._lock:
            if end_ns <= self.close_ns:
                return end_ns
            now_ns = self.clock_ns()
            try:
                receipt = self.broker.renew(
                    lease_id=self.lease_id, fencing_token=self.fencing_token,
                    owner_instance_id=self.owner_instance_id, now_ns=now_ns,
                    lease_duration_ns=min(MAX_RESOURCE_LEASE_DURATION_NS, end_ns + LEASE_CLOSE_NS - now_ns))
            except Exception as exc:
                # Another holder of this lease may have renewed it already (the broker then refuses a renewal that
                # doesn't strictly extend it): take the end the broker holds. Gone, fenced or not later: as before.
                self.view_error = None
                adopted = self._adopt(now_ns)
                reach = min(end_ns, self.close_ns)
                refused = (exc, adopted, self.view_error)
            else:
                self.expires_at_ns = receipt.expires_at_ns
                self.renewals += 1
                return min(end_ns, self.close_ns)
        _renewal_refused(self.lease_id, *refused, end_ns, reach)  # Source338a (B3): a row, after the lock.
        return reach

    def _adopt(self, now_ns: int) -> bool:
        """Take the broker's current expiry when the lease is still active, ours and later than we knew."""
        try:
            view = self.broker.lease_view(self.lease_id)
        except Exception as exc:
            self.view_error = type(exc).__name__  # Source338a (B3): named in the refusal's row only.
            return False
        receipt = view.receipt
        if (view.status != "active" or receipt.fencing_token != self.fencing_token
                or receipt.expires_at_ns <= max(now_ns, self.expires_at_ns)):
            return False
        self.expires_at_ns = receipt.expires_at_ns
        return True


REFUSAL_ROW_SECONDS = 60.0  # Source338a (L6): at most one refusal row a minute for each lease.
_REFUSALS: dict[str, list] = {}  # Lease -> [monotonic time of its last row, refusals since then not yet in a row].
_REFUSALS_LOCK = threading.Lock()


def _renewal_refused(lease_id, error, adopted, view_error, end_ns, reach_ns) -> None:
    """Source338a (B3): the broker refused a renewal. One row: the error's type and code (never its text), whether the
    broker's own later end was taken, and how far short of the wanted end the step may now run. It can't fail a
    step, and it changes nothing the step does. L6: a lease's first refusal leaves a row at once; later ones leave at
    most one row a minute, with `refusals`, how many refusals that row stands for (itself and those folded into it)."""
    try:
        now = time.monotonic()
        with _REFUSALS_LOCK:
            seen = _REFUSALS.get(lease_id)
            if seen is not None and now - seen[0] < REFUSAL_ROW_SECONDS:
                seen[1] += 1
                return
            refusals = 1 + (seen[1] if seen is not None else 0)
            _REFUSALS[lease_id] = [now, 0]
            if len(_REFUSALS) > 256:  # Bounded: leases quiet for over a minute are forgotten first.
                for key in [key for key, row in _REFUSALS.items() if now - row[0] >= REFUSAL_ROW_SECONDS][:128]:
                    _REFUSALS.pop(key, None)
        from .model_call_watch import record_step
        record_step("step_lease.renewal_refused", "The broker refused a step lease renewal", None,
                    {"error_type": type(error).__name__,
                     **({"error_code": error.code[:64]} if isinstance(getattr(error, "code", None), str) else {}),
                     "adopted_broker_end": bool(adopted), **({"view_error_type": view_error} if view_error else {}),
                     "short_by_seconds": round(max(0, end_ns - reach_ns) / 1e9, 3), "refusals": refusals},
                    "adopted" if adopted else "refused", correlation={"lease_id": lease_id},
                    component="harness.step-lease")
    except Exception:
        pass


@contextmanager
def bound(lease: StepLease | None):
    """The lease of the step running on this thread, for work that can't be handed it directly (an own-tools job)."""
    token = _CURRENT.set(lease)
    try:
        yield lease
    finally:
        _CURRENT.reset(token)


def current() -> StepLease | None:
    return _CURRENT.get()


@contextmanager
def bound_for(broker: Any, receipt: Any, *, clock_ns: Callable[[], int] | None = None):
    """Bind a step's lease while its work runs, whichever way it runs (borrowed execution or the step's own model
    execution, such as an own-tools job). The one already bound is kept when it is the same lease, so every holder
    in a step shares one object and one lock."""
    held = current()
    if held is None or held.lease_id != receipt.lease_id or held.fencing_token != receipt.fencing_token:
        held = StepLease.of(broker, receipt, clock_ns=clock_ns)
    with bound(held):
        yield held
