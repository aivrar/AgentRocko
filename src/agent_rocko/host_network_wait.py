"""Wait out the host's network, not the model route (Source253).

When the network drops, every remote route fails at once, before sending anything. Treating each failure as the route's
own cools good logins and walks the backup chain to the weakest route. Here a call that failed before anything arrived
asks whether the host can reach the network at all; if not, it waits for the network and sends the same request again,
up to the person's "Wait for the network before switching models" setting. Nothing arrived, so a retry repeats nothing.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import threading
import time
from urllib.parse import urlsplit

from .model_provider import ModelProviderError, ModelRouteBusy

WAIT_ENV = "AR_HARNESS_NETWORK_WAIT_SECONDS"
DEFAULT_WAIT_SECONDS = 180
MAX_WAIT_SECONDS = 900
CORRELATION_SECONDS = 60.0  # Two providers failing before any byte within this long: the host, not a route.
PROBE_SECONDS = 4.0
BACKOFF_SECONDS = (2.0, 4.0, 8.0, 15.0)
_TICK = 0.25
# Codes a call can end with when the network, not the route, failed. An HTTP status means the server answered.
NETWORK_CODES = frozenset({"name_resolution_failed", "transport_error", "timeout", "provider_server_error",
                           "provider_failed", "cli_exit_error", "provider_unavailable"})
_SENT_NOTHING = frozenset({"name_resolution_failed"})  # Failed before connecting, so nothing can have arrived.

_lock = threading.Lock()
_recent: dict[str, float] = {}
_outage: dict | None = None
_log = None


def use_log(log) -> None:
    global _log
    _log = log


def wait_seconds(environ=os.environ) -> int:
    """The person's setting, read at each wait from the saved settings (harness_settings_live; a start-up override
    still wins); an unreadable value keeps the default."""
    if environ is os.environ:
        from .harness_settings_live import live_env
        raw = live_env(WAIT_ENV, "network_wait_seconds")
    else:
        raw = environ.get(WAIT_ENV)
    try:
        value = DEFAULT_WAIT_SECONDS if raw is None else int(raw)
    except ValueError:
        return DEFAULT_WAIT_SECONDS
    return value if 0 <= value <= MAX_WAIT_SECONDS else DEFAULT_WAIT_SECONDS


def remote_host(origin):
    """The host to probe for a route's origin, or None for a local or unparseable one."""
    try:
        host = urlsplit(origin or "").hostname
    except ValueError:
        return None
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    return None if (address.is_loopback or address.is_private or address.is_link_local) else host


def reachable(host, timeout=PROBE_SECONDS) -> bool:
    """Open and close one connection to the host. Resolution and connect both count; nothing is sent."""
    seen = []

    def probe():
        try:
            with socket.create_connection((host, 443), timeout=timeout):
                seen.append(True)
        except OSError:
            seen.append(False)

    thread = threading.Thread(target=probe, name="host-network-probe", daemon=True)
    thread.start()
    thread.join(timeout + 1.0)  # A resolver that hangs past this counts as unreachable.
    return bool(seen) and seen[0]


def nothing_arrived(error) -> bool:
    if not isinstance(error, ModelProviderError) or isinstance(error, ModelRouteBusy):
        return False  # A full route refused before starting anything; its line already waits for it.
    if error.code not in NETWORK_CODES or error.status_code is not None:
        return False
    first = getattr(error, "first_event_seen", None)
    return first is False or (first is None and error.code in _SENT_NOTHING)


def _note_failure(provider_id, now):
    with _lock:
        _recent[provider_id] = now
        return sum(1 for seen in _recent.values() if now - seen <= CORRELATION_SECONDS)


def network_down(provider_id, origin, *, probe=reachable, clock=time.monotonic) -> bool:
    host = remote_host(origin)
    if host is None:
        return False
    providers = _note_failure(provider_id, clock())
    return providers >= 2 or not probe(host)


def _join(provider_id):
    global _outage
    with _lock:
        if _outage is None:
            _outage = {"started_at": time.time(), "calls_held": 0, "waiting": 0, "providers": set(),
                       "outcomes": set()}
        _outage["calls_held"] += 1
        _outage["waiting"] += 1
        _outage["providers"].add(provider_id)
        return _outage["started_at"]


def _leave(outcome):
    global _outage
    with _lock:
        if _outage is None:
            return
        _outage["waiting"] -= 1
        _outage["outcomes"].add(outcome)
        if _outage["waiting"] > 0:
            return
        done, _outage = _outage, None
        _recent.clear()
    if _log is None:
        return
    try:
        _log.emit(level="INFO", event_type="host_network.outage", component="harness.host-network",
                  message="Calls waited for the host's network instead of switching models",
                  correlation={}, outcome=("recovered" if done["outcomes"] == {"recovered"} else
                                           "gave_up" if "gave_up" in done["outcomes"] else sorted(done["outcomes"])[0]),
                  details={"started_at": round(done["started_at"], 3), "ended_at": round(time.time(), 3),
                           "seconds": round(time.time() - done["started_at"], 3), "calls_held": done["calls_held"],
                           "providers": sorted(done["providers"]), "outcomes": sorted(done["outcomes"])},
                  durable=True)  # Source254: one row per outage; proof reports count them from operations.jsonl.
    except Exception:
        pass


def _forgive(provider_id, since):
    try:
        from .model_route_cooling import forgive_since
        forgive_since(provider_id, since)
    except Exception:
        pass


def call_through_outage(call, *, provider_id, origin, cancellation, stop=None, probe=None,
                        sleep=time.sleep, clock=time.monotonic, budget_seconds=None):
    """Run `call()`; if it failed before anything arrived while the host's network is down, wait and send it again."""
    from .route_call_line import _CALL_CLASS
    from .model_cancellation import raise_model_cancellation
    probe = probe or reachable
    if provider_id is None:
        return call()  # A route with no provider identity has no network to wait for.
    budget = wait_seconds() if budget_seconds is None else budget_seconds
    deadline = since = resume_clock = None
    outcome = None
    host_answered = False  # Source254: once the host answers, a failure that repeats is the route's own.
    try:
        while True:
            try:
                result = call()
                if since is not None:
                    outcome = "recovered"
                return result
            except ModelProviderError as error:
                if (budget <= 0 or cancellation is None or not nothing_arrived(error) or host_answered
                        or not network_down(provider_id, origin, probe=probe, clock=clock)):
                    if since is not None:
                        outcome = "failed_again"
                    raise
                now = clock()
                if since is None:
                    since = _join(provider_id)
                    deadline = now + budget
                _forgive(provider_id, since)
                _, lease_expires_at_ns = _CALL_CLASS.get()
                call_seconds = getattr(error, "call_timeout_seconds", None) or 0.0
                if now >= deadline or (lease_expires_at_ns is not None and
                        lease_expires_at_ns - time.time_ns() < (min(deadline - now, BACKOFF_SECONDS[-1])
                                                                 + call_seconds) * 1_000_000_000):
                    outcome = "gave_up"
                    error.network_down = True  # Source337a R2: the host's network, not the route, failed this call.
                    raise
                hold = getattr(cancellation, "hold_clock", None)
                resume_clock = hold() if callable(hold) else None
                host = remote_host(origin)
                for delay in (*BACKOFF_SECONDS, *([BACKOFF_SECONDS[-1]] * 10_000)):
                    waited = 0.0
                    while waited < delay and clock() < deadline:
                        if cancellation.is_set():
                            outcome = "cancelled"
                            raise_model_cancellation(cancellation)
                        if stop is not None and stop.is_set():
                            outcome = "stopped"
                            raise error
                        sleep(_TICK)
                        waited += _TICK
                    if clock() >= deadline:
                        break
                    if probe(host):
                        host_answered = True
                        break
                if resume_clock is not None:
                    resume_clock()
                    resume_clock = None
    finally:
        if since is not None:
            if resume_clock is not None:
                resume_clock()
            _leave(outcome or "failed_again")
