"""Real relay descriptors and finite DNS admission; no public traffic."""

import concurrent.futures
import socket
import sys
import threading

import pytest

from agent_rocko.browser_connection_proxy import BrowserConnectionProxy
from agent_rocko.browser_control import (
    BrowserNavigationPolicy, BrowserNavigationRejected, _BoundedDnsResolver,
)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux numerical descriptor limit")
@pytest.mark.parametrize("stop", ["eof", "policy", "close"])
def test_high_descriptor_relay_streams_and_stops(stop):
    import fcntl
    import resource

    if resource.getrlimit(resource.RLIMIT_NOFILE)[0] < 1200:
        pytest.skip("requires a soft descriptor limit above 1200")
    left, low_client = socket.socketpair()
    low_upstream, right = socket.socketpair()
    high = []
    for sock in (low_client, low_upstream):
        descriptor = fcntl.fcntl(sock.fileno(), fcntl.F_DUPFD_CLOEXEC, 1100)
        high.append(socket.socket(fileno=descriptor))
        sock.close()
    client, upstream = high
    assert min(sock.fileno() for sock in high) >= 1100
    proxy = BrowserConnectionProxy(lambda *_: ())
    proxy.set_policy("private_exact")
    with proxy._lock:
        proxy._sockets.update(high)
    errors = []
    generation = proxy._generation

    def relay():
        try:
            proxy._relay(client, upstream, generation)
        except OSError:
            if proxy._current(generation):
                errors.append("unexpected transport error")
        except Exception as exc:
            if proxy._current(generation):
                errors.append(type(exc).__name__ + ": " + str(exc))

    thread = threading.Thread(target=relay)
    payload = bytes(range(256)) * 600
    receiver_errors = []

    def receive():
        try:
            right.settimeout(3)
            received = bytearray()
            while len(received) < len(payload):
                value = right.recv(16384)
                if not value:
                    break
                received.extend(value)
            assert received == payload
            right.sendall(b"received")
            if stop == "eof":
                assert right.recv(1) == b""
                right.shutdown(socket.SHUT_WR)
        except Exception as exc:
            receiver_errors.append(repr(exc))

    receiver = threading.Thread(target=receive)
    try:
        thread.start()
        receiver.start()
        left.settimeout(3)
        left.sendall(payload)
        assert left.recv(8) == b"received"
        if stop == "eof":
            left.shutdown(socket.SHUT_WR)
            assert left.recv(1) == b""
        elif stop == "policy":
            proxy.set_policy("public")
        else:
            assert proxy.close()
        thread.join(3)
        receiver.join(3)
        assert not thread.is_alive() and not receiver.is_alive()
        assert not errors and not receiver_errors
    finally:
        proxy.close()
        for sock in (left, right, *high):
            sock.close()
        thread.join(3)
        receiver.join(3)
    for sock in high:
        assert sock.fileno() == -1


def test_six_parallel_public_checks_share_four_finite_dns_slots(monkeypatch):
    release = threading.Event()
    four_running = threading.Event()
    two_waiting = threading.Event()
    lock = threading.Lock()
    calls = 0
    running = 0
    peak = 0
    attempts = 0

    def lookup(host, port, **kwargs):
        nonlocal calls, running, peak
        with lock:
            calls += 1
            running += 1
            peak = max(peak, running)
            if running == 4:
                four_running.set()
        try:
            assert release.wait(3)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", port))]
        finally:
            with lock:
                running -= 1

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    resolver = _BoundedDnsResolver(timeout_seconds=2)
    slots = resolver._slots

    class ObservedSlots:
        def acquire(self, *args, **kwargs):
            nonlocal attempts
            # Signal only after the old nonwaiting attempt, or immediately before
            # a finite wait. Real semaphore admission is unchanged by this fixture.
            if kwargs.get("blocking") is False:
                value = slots.acquire(*args, **kwargs)
            with lock:
                attempts += 1
                if attempts == 6:
                    two_waiting.set()
            if kwargs.get("blocking") is False:
                return value
            return slots.acquire(*args, **kwargs)

        def release(self):
            slots.release()

    resolver._slots = ObservedSlots()
    policy = BrowserNavigationPolicy(resolver=resolver)
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        try:
            first = [pool.submit(policy.validate, "https://shared.test/", policy="public") for _ in range(4)]
            assert four_running.wait(3)
            later = [pool.submit(policy.connection_addresses, "shared.test", 443, "public") for _ in range(2)]
            assert two_waiting.wait(3)
            release.set()
            assert all(f.result().resolved_addresses == ("1.1.1.1",) for f in first)
            assert all(f.result() == ("1.1.1.1",) for f in later)
            assert calls == 6 and peak == 4
        finally:
            release.set()


def test_dns_start_failure_releases_the_slot(monkeypatch):
    resolver = _BoundedDnsResolver(maximum_workers=1, timeout_seconds=1)
    original = threading.Thread.start

    def fail(_thread):
        raise RuntimeError("thread start refused")

    monkeypatch.setattr(threading.Thread, "start", fail)
    with pytest.raises(BrowserNavigationRejected) as error:
        resolver("source.test", 443)
    assert error.value.admission_reason == "dns_start_failed"
    monkeypatch.setattr(threading.Thread, "start", original)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
    ])
    assert resolver("source.test", 443) == ("1.1.1.1",)


def test_timed_out_dns_keeps_its_slot_and_never_admits_mixed_addresses(monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    calls = []

    def lookup(host, port, **kwargs):
        calls.append(host)
        entered.set()
        assert release.wait(4)
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
            for ip in ("1.1.1.1", "127.0.0.1")
        ]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    resolver = _BoundedDnsResolver(maximum_workers=1, timeout_seconds=1)
    policy = BrowserNavigationPolicy(resolver=resolver)
    try:
        with pytest.raises(BrowserNavigationRejected, match="timed out") as error:
            policy.validate("https://mixed.test/", policy="public")
        assert error.value.admission_reason == "dns_timeout"
        assert entered.is_set()
        with pytest.raises(BrowserNavigationRejected) as error:
            policy.connection_addresses("mixed.test", 443, "public")
        assert error.value.admission_reason == "dns_capacity"
        assert calls == ["mixed.test"]
    finally:
        release.set()
    # A fresh resolver checks every address; the timed-out result is not cached.
    with pytest.raises(BrowserNavigationRejected, match="non-global"):
        BrowserNavigationPolicy(resolver=_BoundedDnsResolver()).connection_addresses("mixed.test", 443, "public")
