"""Owned loopback peers exercise real blocked and trickling HTTP I/O."""

from contextlib import contextmanager
import json
import socket
import socketserver
import ssl
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import model_http_control
from agent_rocko.model_call_watch import WatchLimits
from agent_rocko.model_provider import (
    ModelExecutionCancelled, ModelMessage, ModelProviderError, ModelRequest,
    ModelRoute, OpenAICompatibleModelAdapter,
)


@pytest.fixture(autouse=True)
def _calls_sent_as_asked(monkeypatch):
    """Source306: these tests pin the wire of a call sent as asked, as on a route that doesn't stream. Calls sent
    streaming on the wire are tested in test_hosted_calls_stream.py."""
    monkeypatch.setattr("agent_rocko.model_request_context.streams", lambda route: False)


@pytest.fixture(autouse=True)
def short_quiet_limit(monkeypatch):
    """Once text has arrived the watcher's quiet limit ends a stalled stream, not `timeout_seconds`."""
    monkeypatch.setattr("agent_rocko.model_call_watch.LOCAL_LIMITS", WatchLimits(None, 0.3, 200))
    monkeypatch.setattr("agent_rocko.model_call_watch.HOSTED_LIMITS", WatchLimits(30, 0.3, 200))


# Fixed, nonproduction certificate/key for an owned loopback TLS peer.
_TLS_CERT = """-----BEGIN CERTIFICATE-----
MIICyjCCAbKgAwIBAgIBATANBgkqhkiG9w0BAQsFADAeMRwwGgYDVQQDDBNsb2Nh
bC1wcm92aWRlci10ZXN0MB4XDTIwMDEwMTAwMDAwMFoXDTQwMDEwMTAwMDAwMFow
HjEcMBoGA1UEAwwTbG9jYWwtcHJvdmlkZXItdGVzdDCCASIwDQYJKoZIhvcNAQEB
BQADggEPADCCAQoCggEBAMoz7fqtTa9NjrQuEX4090fyqCypp7LExtjBThrW4IiR
Ks27dWZlRBvIDZEttaHicltoOAPVRjpPfb0wDkOdMj8wFroO6JOMjj4Z7CFD0ft/
24R6OTdYIdzTIBHb7aROy67XTMdz2Civubt+jK5gF0MV2OqU3Oxh0QaXLsQ31Sli
BlKZ8pRnZL8pjrc+Q0wBdKZISrSTT0xa4lfrvKfNOp4skt9AliiDewUAPAhyp2ta
Mtf2twgGpFBgNSJBCP0BUoVA5qUHMeqKZFHA9gcL47cpyR7jSG9sWTINxN85rgoS
Hzz1WoUBXFdXJ9+BqulLM7UTts8DPQvhrS0jWV5lFTMCAwEAAaMTMBEwDwYDVR0R
BAgwBocEfwAAATANBgkqhkiG9w0BAQsFAAOCAQEASl/B+7+3JBuwxYUhWwFOr0QS
27SLWZ0pMxEEX++w0CwiEnXFNGt5YZ9qHzWNGfFYbmEZAG8aY7JcMIsD+iOPNjxG
prc2+xIHb+yFkHJsQUssEq80h11yP263XSduDjh6fFvjl5wqdWrBm9OnSMQDuCcc
Pg1FCrvSG8ru072JgVJzEiZMBVAZkI2SJva8sQZB+yaoIAdYTvk0QcWUjHUUJpW/
zd9x38NQQObzkbyO3T2NO68NqcAQRT06v1zTCy3NIJ7RzynxH5aITGY51TwS+NAi
kJEk5thJM7dApFdxCQwe+C2xCl8P2St5Nhg+9HewP15NHukrIPORbuWZ787lJg==
-----END CERTIFICATE-----
"""
_TLS_KEY = """-----BEGIN PRIVATE KEY-----
MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQDKM+36rU2vTY60
LhF+NPdH8qgsqaeyxMbYwU4a1uCIkSrNu3VmZUQbyA2RLbWh4nJbaDgD1UY6T329
MA5DnTI/MBa6DuiTjI4+GewhQ9H7f9uEejk3WCHc0yAR2+2kTsuu10zHc9gor7m7
foyuYBdDFdjqlNzsYdEGly7EN9UpYgZSmfKUZ2S/KY63PkNMAXSmSEq0k09MWuJX
67ynzTqeLJLfQJYog3sFADwIcqdrWjLX9rcIBqRQYDUiQQj9AVKFQOalBzHqimRR
wPYHC+O3Kcke40hvbFkyDcTfOa4KEh889VqFAVxXVyffgarpSzO1E7bPAz0L4a0t
I1leZRUzAgMBAAECggEASgyfc+SApRjZkGmolVgPUQVwCj8tP14p1hpgoJqditXi
34ntkgy21xe5xDeBo2Ha8Fen39t8hwEycpTFPIS2cIaLZCLukI5yTxLOM1ZzcU+f
FBJwnrCDYivdPD0W98u1cve80fQ+LpRACAZtvbRKAJLhJ/NRPq4JzwiRo2ExCqCI
khy4Er8Gcps69EhlnLQzHwplvq3Kc0vg5H2Wv6T6UxDogpkCYG3wJw13KG2Bxj0V
Blg19dhkuQLlJh/Lh2JX4LM9Zc1ahBrVFghUQU1JDpACq/I6g15GA9UNcFNEsZeX
9aebr62pWb34AZC4uuvMjMj77EwZ0ZcpKxvpe4SM5QKBgQD4zuXZHT3AgTink76M
1R80Qp7+YGIXxV4Z/PYU3N/QT3JUvjsJMahDFmjjvvDZIw259EbMNnKU2LTv+ofQ
BFyeabxlaeOeXtROZsSxxP3stRq/RHJvw8YHkRUZd+6cXq9/7tC/i0tjkfLS90gE
/vGShtV/w40z4DAqduTCfYUTvQKBgQDQDCq6zRiH0IG509Ux26rujyHY5rCt9hMv
fDe/XPAdPJY0jkh/tOAsE4s4X9BtDh7AxtT5fWEGregZYp0SeWIlwK5PlsQxkHGG
Zv/uzWqi7nFDZjLu9P6TA1ISonftMnIvH6RTuy+NjDNLncVeuzxyT7bGjwwjXC7r
JkX22FzjrwKBgDf0uAabJ+8qYKZ3eMxNhgYH0aAd5xG3hpFLrcBFaGR96ZWbbsWD
kHb+DDrkD2CWHJkskduNhzlof1DVREQJJxdNalxYcyOD6jVzsVrVldHtbQWFDEOM
gPXksB0ZNuWd+dRIzlO1rQ/InBbMHDtbZtLwVgW04gW/rrVuJcaD2jD1AoGBAMgo
rIOEBvHDvMtX7mlFejKCKoJPj/QOJ28sB0Zo1+qI+8ocicuz7Wj6dJsMM654Q0Yd
BZHy+oI+lmq14YCAn9jKg+m2l5NH8LDqL5lEsC+JUBcUIDSeKL6wFyoufUsLmaeU
vbiBAsMf+8noRJdbdFBWOPbXcUojylAaRn2ys8upAoGBAOdb3NxBPKOVMK89Fh8g
+pMqSRmSsSYqx7tULE1oasLmTaa2N0DrjK1CFy0hGWmYZ+u+H8tv567MUYAQOp8v
NpHKVQeQwEhz/EU6vh/2tGVoPLMeuWdtIWBYbQm3WLl2gRBxEZgAg5luKUmC8K85
XR96OHV3smY3Y6132NOqzuqr
-----END PRIVATE KEY-----
"""



@contextmanager
def peer(phase, *, trickle=False, first_status=200, retry_after=0.1, tls_context=None):
    entered, release, disconnected = threading.Event(), threading.Event(), threading.Event()
    requests = []

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.settimeout(2)
            try:
                if tls_context is not None:
                    self.request = tls_context.wrap_socket(self.request, server_side=True)
                if phase == "tls":
                    self.request.recv(4096)
                    entered.set()
                    release.wait(2)
                    return
                incoming = b""
                while b"\r\n\r\n" not in incoming:
                    incoming += self.request.recv(4096)
                head, body = incoming.split(b"\r\n\r\n", 1)
                size = int(next(line.split(b":", 1)[1] for line in head.split(b"\r\n")
                                if line.lower().startswith(b"content-length:")))
                while len(body) < size:
                    body += self.request.recv(4096)
                requests.append(body)
                if first_status == 429 and len(requests) == 1:
                    self.request.sendall((f"HTTP/1.1 429 Busy\r\nRetry-After: {retry_after}\r\n"
                                          "Content-Length: 0\r\n\r\n").encode())
                    return
                if phase in {"headers", "oob"}:
                    self.request.sendall(b"HTTP/1.1 200 OK\r\nX-Local-Fixture: ")
                    if phase == "oob":
                        self.request.send(b"!", socket.MSG_OOB)
                    next_chunk = b"."
                elif phase == "body":
                    self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n\r\n{")
                    next_chunk = b" "
                elif phase == "success":
                    payload = json.dumps({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}).encode()
                    # Source337a triage: a real JSON answer names its type, which Source306 reads it by.
                    self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                                         + str(len(payload)).encode() + b"\r\n\r\n" + payload)
                    entered.set()
                    # Confirm client closure even when the server offers keepalive.
                    if self.request.recv(1) == b"":
                        disconnected.set()
                    return
                else:
                    self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
                    if phase == "partial":
                        self.request.sendall(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
                    next_chunk = b": heartbeat\n\n"
                entered.set()
                # Silent peers also observe EOF; no server sleeps out the deadline.
                self.request.settimeout(0.01)
                while not release.is_set():
                    if trickle:
                        self.request.sendall(next_chunk)
                    try:
                        if self.request.recv(1) == b"":
                            disconnected.set()
                            return
                    except socket.timeout:
                        pass
            except (OSError, StopIteration):
                disconnected.set()

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), name="provider-test-peer")
    worker.start()
    scheme = "https" if phase == "tls" or tls_context is not None else "http"
    state = SimpleNamespace(
        route=ModelRoute("local.deadline-test", f"{scheme}://127.0.0.1:{server.server_address[1]}/v1", "fixture", "local_only"),
        entered=entered, requests=requests, disconnected=disconnected,
    )
    try:
        yield state
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
        assert not worker.is_alive()
        assert server.socket.fileno() == -1


def request(*, stream):
    return ModelRequest("http-deadline-fixture", (ModelMessage("user", "fixture"),),
                        max_output_tokens=8, stream=stream)


def assert_monitor_stopped():
    assert not [thread for thread in threading.enumerate()
                if thread.name == "ar-provider-http-control"]


@pytest.mark.parametrize("phase", ["headers", "body", "stream", "partial", "tls"])
@pytest.mark.parametrize("cancel", [False, True])
def test_silent_peer_is_interrupted_and_owned_threads_stop(phase, cancel):
    cancellation = threading.Event()
    events = []
    with peer(phase) as provider:
        setter = None
        if cancel:
            def cancel_after_peer_entered():
                assert provider.entered.wait(2)
                cancellation.set()
            setter = threading.Thread(target=cancel_after_peer_entered, name="provider-test-cancel")
            setter.start()
        started = time.monotonic()
        try:
            with pytest.raises(ModelProviderError) as failure:
                OpenAICompatibleModelAdapter(provider.route, timeout_seconds=5 if cancel else 0.2).execute(
                    request(stream=phase in {"stream", "partial"}),
                    cancellation=cancellation, on_stream_event=events.append,
                )
            elapsed = time.monotonic() - started
            assert failure.value.code == ("cancelled" if cancel else "timeout")
            assert elapsed < 1
            assert len(provider.requests) == (0 if phase == "tls" else 1)
            assert_monitor_stopped()
            if phase != "tls":
                assert provider.disconnected.wait(0.5)
        finally:
            if setter is not None:
                setter.join(timeout=2)
                assert not setter.is_alive()


@pytest.mark.parametrize("phase", ["headers", "body", "stream", "partial"])
def test_trickling_bytes_cannot_extend_total_deadline_or_replay_output(phase):
    events = []
    with peer(phase, trickle=True) as provider:
        started = time.monotonic()
        with pytest.raises(ModelProviderError) as failure:
            OpenAICompatibleModelAdapter(provider.route, timeout_seconds=0.2).execute(
                request(stream=phase in {"stream", "partial"}), on_stream_event=events.append,
            )
        elapsed = time.monotonic() - started
        assert failure.value.code == "timeout"
        assert 0.15 <= elapsed < 0.8
        assert len(provider.requests) == 1
        if phase == "partial":
            assert [event.delta for event in events if event.delta] == ["partial"]
            assert failure.value.watch_reason == "gone_quiet"  # Keep-alives after text can't hold it open.
        assert provider.disconnected.wait(0.5)
        assert_monitor_stopped()


def test_cancellation_after_partial_output_does_not_replay_or_emit_more():
    cancellation = threading.Event()
    events = []

    def observe(event):
        events.append(event)
        if event.delta:
            cancellation.set()

    with peer("partial", trickle=True) as provider:
        with pytest.raises(ModelExecutionCancelled):
            OpenAICompatibleModelAdapter(provider.route, timeout_seconds=5).execute(
                request(stream=True), cancellation=cancellation, on_stream_event=observe,
            )
        assert len(provider.requests) == 1
        assert [event.delta for event in events if event.delta] == ["partial"]
        assert provider.disconnected.wait(0.5)
        assert_monitor_stopped()


def test_retry_backoff_and_next_response_share_the_original_deadline():
    with peer("body", trickle=True, first_status=429, retry_after=0.3) as provider:
        started = time.monotonic()
        with pytest.raises(ModelProviderError) as failure:
            OpenAICompatibleModelAdapter(provider.route, timeout_seconds=0.4).execute(request(stream=False))
        elapsed = time.monotonic() - started
        assert failure.value.code == "timeout"
        assert 0.35 <= elapsed < 0.6  # A restarted 400 ms budget would last at least 700 ms.
        assert len(provider.requests) == 2
        assert provider.requests[0] == provider.requests[1]
        assert_monitor_stopped()


def test_out_of_band_peer_data_does_not_spin_regular_read_waits(monkeypatch):
    selects = []
    original = model_http_control.select.select

    def counted_select(*args):
        selects.append(None)
        return original(*args)

    # Count only this helper's calls, without patching process-global select.
    monkeypatch.setattr(model_http_control, "select", SimpleNamespace(select=counted_select))
    with peer("oob") as provider:
        with pytest.raises(ModelProviderError) as failure:
            OpenAICompatibleModelAdapter(provider.route, timeout_seconds=0.2).execute(request(stream=False))
        assert failure.value.code == "timeout"
        assert len(selects) < 50
        assert len(provider.requests) == 1
        assert provider.disconnected.wait(0.5)


def test_repeated_success_closes_connections_and_joins_each_monitor():
    with peer("success") as provider:
        for _ in range(4):
            provider.disconnected.clear()
            result = OpenAICompatibleModelAdapter(provider.route, timeout_seconds=2).execute(request(stream=False))
            assert result.content == "ok"
            assert provider.disconnected.wait(0.5)
            assert_monitor_stopped()
        assert len(provider.requests) == 4


@pytest.mark.parametrize("cancel", [False, True])
def test_late_synchronous_resolution_never_opens_a_socket(monkeypatch, cancel):
    cancellation = threading.Event()
    opened = []

    def resolve(*args, **kwargs):
        if cancel:
            cancellation.set()
        else:
            time.sleep(0.12)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 1))]

    # Replace this helper's module binding, never the process-global socket module.
    local_socket = SimpleNamespace(**vars(socket))
    local_socket.getaddrinfo = resolve
    monkeypatch.setattr(model_http_control, "socket", local_socket)
    monkeypatch.setattr(model_http_control, "_ControlledSocket", lambda *args: opened.append(args))
    route = ModelRoute("local.dns-test", "http://localhost:1/v1", "fixture", "local_only")
    with pytest.raises(ModelProviderError) as failure:
        OpenAICompatibleModelAdapter(route, timeout_seconds=0.1).execute(request(stream=False), cancellation=cancellation)
    assert failure.value.code == ("cancelled" if cancel else "timeout")
    assert opened == []
    assert_monitor_stopped()


@pytest.fixture
def trusted_tls(tmp_path, monkeypatch):
    certificate, key = tmp_path / "local-cert.pem", tmp_path / "local-key.pem"
    certificate.write_text(_TLS_CERT, encoding="ascii")
    key.write_text(_TLS_KEY, encoding="ascii")
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certificate, key)

    class TrustedConnection(model_http_control._ControlledHTTPSConnection):
        def __init__(self, *args, **kwargs):
            kwargs["context"] = ssl.create_default_context(cafile=str(certificate))
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(model_http_control, "_ControlledHTTPSConnection", TrustedConnection)
    return server_context


def test_verified_tls_success_preserves_http_reading_and_socket_ownership(trusted_tls):
    with peer("success", tls_context=trusted_tls) as provider:
        result = OpenAICompatibleModelAdapter(provider.route, timeout_seconds=2).execute(request(stream=False))
        assert result.content == "ok"
        assert len(provider.requests) == 1
        assert provider.disconnected.wait(0.5)
        assert_monitor_stopped()


def test_default_tls_still_rejects_an_untrusted_peer(tmp_path):
    certificate, key = tmp_path / "local-cert.pem", tmp_path / "local-key.pem"
    certificate.write_text(_TLS_CERT, encoding="ascii")
    key.write_text(_TLS_KEY, encoding="ascii")
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certificate, key)
    with peer("success", tls_context=server_context) as provider:
        with pytest.raises(ModelProviderError) as failure:
            OpenAICompatibleModelAdapter(provider.route, timeout_seconds=2).execute(request(stream=False))
        assert failure.value.code == "transport_error"
        assert provider.requests == []
        assert_monitor_stopped()


@pytest.mark.parametrize("cancel", [False, True])
def test_verified_tls_partial_stream_is_bounded_and_never_replayed(trusted_tls, cancel):
    cancellation = threading.Event()
    events = []

    def observe(event):
        events.append(event)
        if cancel and event.delta:
            cancellation.set()

    with peer("partial", trickle=True, tls_context=trusted_tls) as provider:
        started = time.monotonic()
        with pytest.raises(ModelProviderError) as failure:
            OpenAICompatibleModelAdapter(provider.route, timeout_seconds=2 if cancel else 0.2).execute(
                request(stream=True), cancellation=cancellation, on_stream_event=observe,
            )
        assert failure.value.code == ("cancelled" if cancel else "timeout")
        assert time.monotonic() - started < 0.8
        assert len(provider.requests) == 1
        assert [event.delta for event in events if event.delta] == ["partial"]
        assert provider.disconnected.wait(0.5)
        assert_monitor_stopped()


@pytest.mark.parametrize("cancel", [False, True])
def test_backpressured_request_send_stops_and_closes_its_owned_socket(cancel):
    sender, receiver = socket.socketpair()
    controlled = model_http_control._ControlledSocket(fileno=sender.detach())
    controlled.setblocking(False)
    controlled.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
    receiver.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    cancellation = threading.Event()
    timer = threading.Timer(0.05, cancellation.set) if cancel else None
    started = time.monotonic()
    try:
        with pytest.raises(model_http_control.HTTPExecutionStopped) as failure:
            with model_http_control.HTTPExecutionControl(2 if cancel else 0.15, cancellation) as control:
                controlled.execution_control = control
                control.track(controlled)
                if timer is not None:
                    timer.start()
                # Windows accepts a large first write despite SO_SNDBUF; later
                # writes expose backpressure from the peer that never reads.
                chunk = b"x" * (1024 * 1024)
                for _ in range(16):
                    controlled.sendall(chunk)
        assert failure.value.reason == ("cancelled" if cancel else "timeout")
        assert time.monotonic() - started < 0.8
        assert controlled.fileno() == -1
        assert receiver.recv(1) == b"x"  # Interruption happened after a partial send.
        assert_monitor_stopped()
    finally:
        controlled.close()
        receiver.close()
        if timer is not None:
            timer.cancel()
            timer.join(timeout=1)
            assert not timer.is_alive()
