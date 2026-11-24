"""Connection admission, pinned fallback, streaming and owned cleanup."""

import ipaddress
import socket
import struct
import threading
from types import SimpleNamespace

import pytest

from agent_rocko import browser_connection_proxy as proxy_module
from agent_rocko.browser_connection_proxy import BrowserConnectionProxy
from agent_rocko.browser_control import BrowserNavigationPolicy, BrowserNavigationRejected


def _read(sock, count):
    output = bytearray()
    while len(output) < count:
        data = sock.recv(count - len(output))
        if not data:
            break
        output.extend(data)
    return bytes(output)


def _request(proxy, host, port, *, command=1):
    client = socket.create_connection(("127.0.0.1", proxy.port), timeout=3)
    client.sendall(b"\x05\x01\x00")
    assert _read(client, 2) == b"\x05\x00"
    name = host.encode("ascii")
    client.sendall(bytes([5, command, 0, 3, len(name)]) + name + struct.pack("!H", port))
    response = _read(client, 10)
    return client, response


def test_startup_connections_do_not_resolve_before_navigation():
    resolved = []
    proxy = BrowserConnectionProxy(lambda *args: resolved.append(args))
    try:
        client, reply = _request(proxy, "startup.test", 443)
        with client:
            assert reply[:2] == b"\x05\x02"
        assert not resolved
    finally:
        assert proxy.close()


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "localhost", "mixed.test"])
def test_public_connection_never_accepts_any_private_address(host):
    policy = BrowserNavigationPolicy(resolver=lambda *_: ("1.1.1.1", "127.0.0.1"))
    proxy = BrowserConnectionProxy(policy.connection_addresses)
    proxy.set_policy("public")
    try:
        client, reply = _request(proxy, host, 80)
        with client:
            assert reply[:2] == b"\x05\x02"
    finally:
        assert proxy.close()


def test_rebinding_between_url_validation_and_connect_is_rechecked():
    values = iter([("1.1.1.1",), ("127.0.0.1",)])
    policy = BrowserNavigationPolicy(resolver=lambda *_: next(values))
    assert policy.validate("https://changing.test", policy="public").resolved_addresses == ("1.1.1.1",)
    proxy = BrowserConnectionProxy(policy.connection_addresses)
    proxy.set_policy("public")
    try:
        client, reply = _request(proxy, "changing.test", 443)
        with client:
            assert reply[:2] == b"\x05\x02"
    finally:
        assert proxy.close()


def test_connect_uses_numeric_checked_addresses_and_tries_next_family(monkeypatch):
    targets = []
    sockets = []

    class Sock:
        def __init__(self, family, kind):
            self.closed = False
            sockets.append(self)

        def settimeout(self, timeout):
            assert 0 < timeout <= 1.5

        def connect(self, target):
            ipaddress.ip_address(target[0])
            targets.append(target)
            if len(target) == 4:
                raise OSError("IPv6 is unavailable on this host")

        def shutdown(self, _how):
            pass

        def close(self):
            self.closed = True

    # Replacing this module's socket facade leaves every real socket in other tests alone.
    monkeypatch.setattr(proxy_module, "socket", SimpleNamespace(
        socket=Sock, AF_INET=socket.AF_INET, AF_INET6=socket.AF_INET6,
        SOCK_STREAM=socket.SOCK_STREAM, SHUT_RDWR=socket.SHUT_RDWR,
    ))
    proxy = BrowserConnectionProxy.__new__(BrowserConnectionProxy)
    proxy._lock = threading.Lock()
    proxy._stopped = threading.Event()
    proxy._generation = 0
    proxy._sockets = set()
    result = proxy._connect(("2606:4700:4700::1111", "1.1.1.1"), 443, 0)
    assert targets == [("2606:4700:4700::1111", 443, 0, 0), ("1.1.1.1", 443)]
    assert sockets[0].closed and result is sockets[1]
    assert proxy._sockets == {result}
    with pytest.raises(ValueError):
        proxy._connect(("1.1.1.1", "unchecked-host.test"), 443, 0)
    assert len(targets) == 2


@pytest.mark.parametrize("command", [2, 3])
def test_bind_and_udp_are_never_admitted(command):
    called = []
    proxy = BrowserConnectionProxy(lambda *_: called.append(True))
    proxy.set_policy("public")
    try:
        client, reply = _request(proxy, "unused.test", 80, command=command)
        with client:
            assert reply[:2] == b"\x05\x02"
        assert not called
    finally:
        assert proxy.close()


def test_private_endpoint_is_exact_and_public_mode_stays_public():
    policy = BrowserNavigationPolicy(("http://127.0.0.1:4321", "https://[::1]:4322"))
    assert policy.connection_addresses("127.0.0.1", 4321, "private_exact") == ("127.0.0.1",)
    assert policy.connection_addresses("::1", 4322, "private_exact") == ("::1",)
    for host, port, mode in (("127.0.0.1", 4322, "private_exact"), ("127.0.0.2", 4321, "private_exact"), ("127.0.0.1", 4321, "public")):
        with pytest.raises(BrowserNavigationRejected):
            policy.connection_addresses(host, port, mode)


def test_streaming_and_half_close_preserve_bytes_then_close_all_owned_sockets():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3)
    port = listener.getsockname()[1]
    received = []
    payload = bytes(range(256)) * 600

    def serve():
        connection, _ = listener.accept()
        with connection:
            connection.settimeout(3)
            value = bytearray()
            while data := connection.recv(10000):
                value.extend(data)
            received.append(bytes(value))
            connection.sendall(bytes(value)[::-1])

    worker = threading.Thread(target=serve)
    worker.start()
    policy = BrowserNavigationPolicy((f"http://127.0.0.1:{port}",))
    proxy = BrowserConnectionProxy(policy.connection_addresses)
    proxy.set_policy("private_exact")
    try:
        client, reply = _request(proxy, "127.0.0.1", port)
        with client:
            assert reply[:2] == b"\x05\x00"
            client.sendall(payload)
            client.shutdown(socket.SHUT_WR)
            assert _read(client, len(payload) + 1) == payload[::-1]
        worker.join(3)
        assert not worker.is_alive() and received == [payload]
    finally:
        listener.close()
        assert proxy.close()
    assert not proxy._sockets
    assert all(not thread.is_alive() for thread in proxy._workers)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", proxy.port), timeout=0.2)


def test_policy_change_fences_inflight_resolution_and_closes_idle_handshake():
    entered, release = threading.Event(), threading.Event()
    policy = BrowserNavigationPolicy(("http://127.0.0.1:4321",))

    def resolve(host, port, mode):
        entered.set()
        assert release.wait(3)
        return policy.connection_addresses(host, port, mode)

    proxy = BrowserConnectionProxy(resolve)
    proxy.set_policy("private_exact")
    client = socket.create_connection(("127.0.0.1", proxy.port), timeout=3)
    client.sendall(b"\x05\x01\x00")
    assert _read(client, 2) == b"\x05\x00"
    client.sendall(b"\x05\x01\x00\x01\x7f\x00\x00\x01" + struct.pack("!H", 4321))
    assert entered.wait(3)
    proxy.set_policy("public")
    release.set()
    with client:
        assert client.recv(10) == b""
    idle = socket.create_connection(("127.0.0.1", proxy.port), timeout=3)
    assert proxy.close()
    with idle:
        try:
            assert idle.recv(10) == b""
        except ConnectionResetError:
            pass


def test_proxy_capacity_is_bounded_and_released(monkeypatch):
    monkeypatch.setattr(proxy_module, "MAX_CONNECTIONS", 1)
    proxy = BrowserConnectionProxy(lambda *_: ("1.1.1.1",))
    first = socket.create_connection(("127.0.0.1", proxy.port), timeout=3)
    try:
        first.sendall(b"\x05\x01\x00")
        assert _read(first, 2) == b"\x05\x00"
        second = socket.create_connection(("127.0.0.1", proxy.port), timeout=3)
        with second:
            assert second.recv(1) == b""
        assert len(proxy._workers) == 1
    finally:
        first.close()
        assert proxy.close()
