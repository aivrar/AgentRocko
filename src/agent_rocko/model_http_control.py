"""Own one HTTP exchange's deadline, cancellable I/O, and active socket.

No background request worker or retry policy lives here. OS name resolution is
synchronous; its elapsed time counts against the deadline, but getaddrinfo itself
cannot be preempted. A late resolution must never dispatch a connection.
"""

from __future__ import annotations

import errno
import http.client
import select
import socket
import ssl
import threading
import time


def _wait_socket_io(active, *, reading: bool, timeout: float) -> bool:
    """Wait for socket readiness without Linux select() FD_SETSIZE (1024) limits."""
    wait = max(0.0, timeout)
    if hasattr(select, "poll") and (isinstance(active, int) or callable(getattr(active, "fileno", None))):
        poller = select.poll()
        mask = select.POLLIN if reading else (select.POLLOUT | select.POLLERR | select.POLLHUP)
        poller.register(active, mask)
        return bool(poller.poll(max(1, int(wait * 1000)) if wait > 0 else 0))
    if reading:
        ready, _, _ = select.select([active], [], [], wait)
        return bool(ready)
    _r, writable, exceptional = select.select([], [active], [active], wait)
    return bool(writable or exceptional)


class HTTPExecutionStopped(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class HTTPExecutionControl:
    def __init__(self, timeout_seconds, cancellation, watch=None):
        self.deadline = time.monotonic() + timeout_seconds
        self.cancellation = cancellation
        self.watch = watch
        self._socket = None
        self._reason = None

    def __enter__(self):
        self.check()
        return self

    def __exit__(self, error_type, error, traceback):
        try:
            if error_type is None:
                self.check()
        finally:
            if self._socket is not None:
                self._socket.close()
        return False

    def _observed_reason(self):
        if self.cancellation is not None and self.cancellation.is_set():
            return "cancelled"
        if self.watch is not None:
            self.watch.check()
            return "timeout" if self.watch.past_backstop(self.deadline) else None
        if time.monotonic() >= self.deadline:
            return "timeout"
        return None

    def check(self):
        if self._reason is None:
            self._reason = self._observed_reason()
        if self._reason is not None:
            raise HTTPExecutionStopped(self._reason)

    def remaining(self):
        self.check()
        # Past the backstop with text arriving, keep the 20 ms poll rather than waking every 1 ms.
        floor = 0.02 if self.watch is not None and self.watch.has_text else 0.001
        return max(floor, self.deadline - time.monotonic())

    def track(self, active):
        self._socket = active
        self.check()

    def wait_for_io(self, active, *, reading):
        self.check()
        _wait_socket_io(active, reading=reading, timeout=min(0.02, self.remaining()))
        self.check()

    def resolve(self, host, port):
        self.check()
        try:
            return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        finally:
            # No socket may be opened after a cancelled or late DNS lookup.
            self.check()

    def connect(self, address, timeout=None, source_address=None, *, validate=None):
        addresses = self.resolve(*address)
        if validate is not None:
            validate(addresses)
        pending = {errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY,
                   getattr(errno, "WSAEWOULDBLOCK", 10035),
                   getattr(errno, "WSAEINPROGRESS", 10036)}
        last_error = None
        for family, kind, protocol, _name, sockaddr in addresses:
            self.check()
            active = None
            try:
                active = _ControlledSocket(family, kind, protocol)
                active.execution_control = self
                self.track(active)
                if source_address is not None:
                    active.bind(source_address)
                active.setblocking(False)
                outcome = active.connect_ex(sockaddr)
                while outcome in pending:
                    self.check()
                    if _wait_socket_io(active, reading=False, timeout=min(0.02, self.remaining())):
                        outcome = active.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                self.check()
                if outcome not in (0, errno.EISCONN):
                    raise OSError(outcome, "provider connection failed")
                return active
            except BaseException as error:
                if active is not None:
                    active.close()
                self.check()
                if not isinstance(error, OSError):
                    raise
                last_error = error
        if last_error is not None:
            raise last_error
        raise OSError("provider hostname resolved without stream addresses")

    def connection(self, host, port, *, secure, validate=None):
        if secure:
            connection = _ControlledHTTPSConnection(host, port, timeout=self.remaining(), context=shared_tls_context())
        else:
            connection = http.client.HTTPConnection(host, port, timeout=self.remaining())
        connection._create_connection = lambda address, timeout, source_address: self.connect(
            address, timeout, source_address, validate=validate,
        )
        if secure:
            connection.execution_control = self
        return connection


_shared_tls = (None, None)  # (the default HTTPS context factory it was built with, the context)
_shared_tls_lock = threading.Lock()


def shared_tls_context():
    """W19.5 (Shard 4 M3): one client TLS context per process for these connections, instead of a new one (and a new
    load of the system CA store) per hosted call. Built as http.client builds its own default (verified, hostname
    checked, ALPN http/1.1) from ssl._create_default_https_context, and built again when that factory is replaced (a
    test trusting its own certificate), so verification is exactly what a per-call default context would do. Only
    _ControlledHTTPSConnection uses it."""
    global _shared_tls
    factory = ssl._create_default_https_context
    with _shared_tls_lock:
        built_with, context = _shared_tls
        if context is None or built_with is not factory:
            context = factory()
            context.set_alpn_protocols(["http/1.1"])
            if context.post_handshake_auth is not None:
                context.post_handshake_auth = True
            context.sslsocket_class = _ControlledSSLSocket
            _shared_tls = (factory, context)
        return context


class _ControlledHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        http.client.HTTPConnection.connect(self)
        server_hostname = self._tunnel_host or self.host
        self.execution_control.check()
        # The shared context is this module's own (shared_tls_context); an injected one is the caller's. Neither is a
        # global SSL/socket patch.
        self._context.sslsocket_class = _ControlledSSLSocket
        self.sock = self._context.wrap_socket(
            self.sock, server_hostname=server_hostname, do_handshake_on_connect=False,
        )
        self.sock.execution_control = self.execution_control
        self.execution_control.track(self.sock)
        self.sock.setblocking(False)
        self.sock.do_handshake()
        self.execution_control.check()


class _ControlledIO:
    """Blocking socket API over owned nonblocking I/O; no request worker thread.

    socket.makefile/HTTPResponse retain their existing buffering and parsing.
    Their recv_into and sendall calls only wait in short, cancellable selects.
    """

    def _perform(self, operation, reading, *args):
        while True:
            self.execution_control.check()
            try:
                result = operation(*args)
            except ssl.SSLWantReadError:
                self.execution_control.wait_for_io(self, reading=True)
            except ssl.SSLWantWriteError:
                self.execution_control.wait_for_io(self, reading=False)
            except BlockingIOError:
                self.execution_control.wait_for_io(self, reading=reading)
            except InterruptedError:
                continue
            else:
                self.execution_control.check()
                return result

    def recv_into(self, buffer, nbytes=0, flags=0):
        return self._perform(super().recv_into, True, buffer, nbytes, flags)

    def recv(self, size, flags=0):
        return self._perform(super().recv, True, size, flags)

    def send(self, data, flags=0):
        return self._perform(super().send, False, data, flags)

    def sendall(self, data, flags=0):
        with memoryview(data) as view:
            sent = 0
            while sent < len(view):
                count = self.send(view[sent:], flags)
                if count == 0:
                    raise OSError("provider socket stopped accepting request bytes")
                sent += count


class _ControlledSocket(_ControlledIO, socket.socket):
    pass


class _ControlledSSLSocket(_ControlledIO, ssl.SSLSocket):
    def do_handshake(self, block=False):
        return self._perform(super().do_handshake, True, False)
