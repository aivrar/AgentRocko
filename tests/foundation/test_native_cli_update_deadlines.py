"""Actual local TLS peers qualify update checks without upstream/model calls."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import ssl
import threading
import time

import pytest

from agent_rocko.native_cli_updates import BoundedNativeCliUpdateFetcher, NativeCliUpdateError
from .test_model_provider_deadlines import _TLS_CERT, _TLS_KEY


@pytest.fixture
def trusted_context(tmp_path, monkeypatch):
    cert, key = tmp_path / "peer.pem", tmp_path / "peer.key"
    cert.write_text(_TLS_CERT)
    key.write_text(_TLS_KEY)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert, key)
    original = ssl.create_default_context
    def trusted(*args, **kwargs):
        kwargs["cafile"] = str(cert)
        return original(*args, **kwargs)
    monkeypatch.setattr(ssl, "create_default_context", trusted)
    monkeypatch.setattr(ssl, "_create_default_https_context", trusted)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    return server_context


@contextmanager
def update_peer(context, mode):
    paths = []
    stopped = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            paths.append(self.path)
            try:
                if mode == "redirect" and self.path == "/start":
                    stopped.wait(0.3)
                    self.send_response(302)
                    self.send_header("Location", "/version")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if mode == "cross_host":
                    self.send_response(302)
                    self.send_header("Location", "https://elsewhere.invalid/version")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if mode == "headers":
                    self.connection.sendall(b"HTTP/1.0 200 OK\r\nX-Test: ")
                    for _ in range(12):
                        self.connection.sendall(b".")
                        if stopped.wait(0.1):
                            return
                    self.connection.sendall(b"\r\nContent-Length: 7\r\n\r\n1.0.13\n")
                    return
                payload = b"1.0.13\n"
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                for byte in payload:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    if mode in {"body", "redirect"} and stopped.wait(0.12):
                        return
            except OSError:
                pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), name="update-test-peer")
    worker.start()
    try:
        yield f"https://127.0.0.1:{server.server_port}/start", paths
    finally:
        stopped.set()
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
        assert not worker.is_alive() and server.socket.fileno() == -1


@pytest.mark.parametrize("mode", ["body", "headers", "redirect"])
def test_continuing_bytes_and_redirects_share_one_total_deadline(trusted_context, mode):
    with update_peer(trusted_context, mode) as (url, paths):
        started = time.monotonic()
        with pytest.raises(NativeCliUpdateError):
            BoundedNativeCliUpdateFetcher().fetch(url, accept="text/plain", timeout_seconds=0.5)
        assert time.monotonic() - started < 1.2
        assert paths == (["/start", "/version"] if mode == "redirect" else ["/start"])


def test_verified_tls_success_and_cross_host_rejection(trusted_context):
    with update_peer(trusted_context, "success") as (url, paths):
        assert BoundedNativeCliUpdateFetcher().fetch(url, accept="text/plain", timeout_seconds=1) == b"1.0.13\n"
        assert paths == ["/start"]
    with update_peer(trusted_context, "cross_host") as (url, paths):
        with pytest.raises(NativeCliUpdateError):
            BoundedNativeCliUpdateFetcher().fetch(url, accept="text/plain", timeout_seconds=1)
        assert paths == ["/start"]
