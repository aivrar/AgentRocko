"""Source291 (fix 1): the job proxy is a CLI job's only way out. Requests go over a real Unix socket to a real proxy;
the resolver is the one thing chosen per test, so a name that resolves to a local address is checked the way DNS
rebinding would try it. A public connection is proven in the sandbox escape test, which has the network."""
from __future__ import annotations

import os
import socket
import uuid
from pathlib import Path

import pytest

from agent_rocko.cli_job_proxy import JobProxy, _split_target, address_refusal

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the job proxy listens on a Unix socket")


@pytest.mark.parametrize("address,reason", [
    ("127.0.0.1", "loopback"), ("127.8.9.10", "loopback"), ("::1", "loopback"),
    ("::ffff:127.0.0.1", "loopback"),
    ("10.1.2.3", "private"), ("172.16.0.1", "private"), ("192.168.1.1", "private"), ("100.64.0.1", "private"),
    ("fc00::1", "private"), ("fd12:3456::1", "private"),
    ("169.254.169.254", "link_local"), ("fe80::1", "link_local"), ("fe80::1%eth0", "link_local"),
    ("224.0.0.1", "special"), ("0.0.0.0", "special"), ("::", "special"), ("240.0.0.1", "special"),
    ("64:ff9b::7f00:1", "special"), ("64:ff9b:1::1", "special"), ("2002:7f00:1::", "tunnelled"),
    ("93.184.215.14", None), ("2606:4700:4700::1111", None),
    ("example.com", "not_an_address"),
])
def test_only_public_addresses_pass(address, reason):
    assert address_refusal(address) == reason


def test_the_wsl_host_and_nameservers_are_refused_even_when_they_look_public():
    assert address_refusal("8.8.8.8", frozenset({"8.8.8.8"})) == "host_address"
    assert address_refusal("::ffff:8.8.8.8", frozenset({"8.8.8.8"})) == "host_address"


@pytest.mark.parametrize("target,default,expected", [
    ("example.com:443", 443, ("example.com", 443)), ("Example.COM.", 80, ("example.com", 80)),
    ("[::1]:8443", 443, ("::1", 8443)), ("::1", 443, ("::1", 443)),
])
def test_targets_split_into_host_and_port(target, default, expected):
    assert _split_target(target, default) == expected


@pytest.fixture
def proxy_for(tmp_path):
    made = []

    def make(answers=None, **options):
        asked = []

        def resolver(host, port, type=None):
            asked.append(host)
            return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
                    for a in (answers or {}).get(host, [])]

        records = []
        # A short path: a Unix socket path is limited to about 100 bytes.
        path = Path("/tmp") / f"ar-proxy-test-{uuid.uuid4().hex[:8]}.sock"
        proxy = JobProxy(path, resolver=resolver, on_record=records.append, extra_blocked=frozenset(), **options)
        proxy.start()
        made.append(proxy)
        return proxy, records, asked

    yield make
    for proxy in made:
        proxy.close()


def _ask(proxy: JobProxy, request: bytes) -> str:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(10)
        sock.connect(str(proxy.socket_path))
        sock.sendall(request)
        return sock.recv(200).decode("latin-1").split("\r\n")[0]


@pytest.mark.parametrize("request_bytes,answers,reason", [
    # A public-looking name that resolves to loopback (rebinding) or only to private addresses.
    (b"CONNECT rebind.example:443 HTTP/1.1\r\n\r\n", {"rebind.example": ["127.0.0.1"]}, "loopback"),
    (b"CONNECT inside.example:443 HTTP/1.1\r\n\r\n", {"inside.example": ["10.0.0.5", "192.168.0.9"]}, "private"),
    (b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n", {}, "loopback"),
    (b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n", {}, "loopback"),
    (b"CONNECT 169.254.169.254:80 HTTP/1.1\r\n\r\n", {}, "link_local"),
    (b"CONNECT example.com:22 HTTP/1.1\r\n\r\n", {}, "port"),
    (b"CONNECT 127.0.0.1:10190 HTTP/1.1\r\n\r\n", {}, "port"),
    (b"GET http://127.0.0.1/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", {}, "loopback"),
    (b"CONNECT nowhere.example:443 HTTP/1.1\r\n\r\n", {}, "unresolved"),
    (b"GET /relative HTTP/1.1\r\n\r\n", {}, "bad_request"),
    (b"NONSENSE\r\n\r\n", {}, "bad_request"),
])
def test_every_way_to_a_local_address_is_refused_and_recorded(proxy_for, request_bytes, answers, reason):
    proxy, records, _ = proxy_for(answers)
    assert _ask(proxy, request_bytes) == "HTTP/1.1 403 Forbidden"
    assert [row["reason"] for row in records] == [reason]
    signal = proxy.signal()
    assert (signal["refused"], signal["open"], signal["opened_total"]) == (1, 0, 0)


def test_an_internet_off_job_reaches_only_listed_hosts_and_never_resolves_others(proxy_for):
    proxy, records, asked = proxy_for({"api.example": ["127.0.0.1"]}, mode="allowlist",
                                      allowed_hosts=frozenset({"api.example", "*.api.example"}))
    assert _ask(proxy, b"CONNECT other.example:443 HTTP/1.1\r\n\r\n") == "HTTP/1.1 403 Forbidden"
    assert asked == [] and records[-1]["reason"] == "not_on_allowlist"
    # A listed host still goes through the address check; Source295 lists a subdomain only as an explicit "*." entry.
    assert _ask(proxy, b"CONNECT sub.api.example:443 HTTP/1.1\r\n\r\n") == "HTTP/1.1 403 Forbidden"
    assert asked == ["sub.api.example"] and records[-1]["reason"] == "unresolved"


def test_closing_the_proxy_removes_its_socket_and_refuses_new_clients(proxy_for):
    proxy, _, _ = proxy_for()
    proxy.close()
    assert not proxy.socket_path.exists()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock, pytest.raises(OSError):
        sock.connect(str(proxy.socket_path))


def test_a_proxy_mode_must_be_known(tmp_path):
    with pytest.raises(ValueError):
        JobProxy(tmp_path / "p.sock", mode="open")
