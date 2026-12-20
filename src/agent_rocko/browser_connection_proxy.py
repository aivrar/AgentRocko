"""Owned SOCKS5 TCP transport; browsers never resolve approved targets again.

This is not a general proxy service. One loopback listener belongs to one browser,
accepts CONNECT only, and has bounded handshakes, connections and relay buffers.
TLS, HTTP, redirects and WebSockets remain browser protocols, not rewritten here.
"""

from __future__ import annotations

import hashlib
import ipaddress
import selectors
import socket
import struct
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence

# Above Chromium's default of 32 sockets per proxy, so a busy page is not refused.
MAX_CONNECTIONS = 64
MAX_FAILURE_RECORDS = 32
BUFFER_BYTES = 64 * 1024
HANDSHAKE_SECONDS = 5.0
CONNECT_SECONDS = 5.0
# While every slot is taken, new connections wait in the listen backlog this long
# for a slot to free before the oldest waiting one is refused.
ADMISSION_WAIT_SECONDS = 1.5
# A relay with no traffic in either direction for this long is closed.
IDLE_TIMEOUT_SECONDS = 120.0
# After one side has closed, a relay with no traffic for this long is closed.
HALF_CLOSE_TIMEOUT_SECONDS = 10.0


_ADMISSION_REASONS = frozenset({
    "policy_rejected", "dns_capacity", "dns_timeout", "dns_start_failed",
    "dns_failed", "dns_result_invalid",
})


class BrowserAddressAdmissionError(RuntimeError):
    """Typed local refusal; only the finite reason may enter connection evidence."""

    def __init__(self, *args, reason: str = "policy_rejected") -> None:
        if not isinstance(reason, str) or reason not in _ADMISSION_REASONS:
            raise ValueError("unsupported browser address admission reason")
        super().__init__(*args)
        self.admission_reason = reason


def _receive(sock: socket.socket, size: int, deadline: float) -> bytes:
    result = bytearray()
    while len(result) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise OSError("browser proxy handshake timed out")
        sock.settimeout(remaining)
        chunk = sock.recv(size - len(result))
        if not chunk:
            raise OSError("browser proxy handshake ended early")
        result.extend(chunk)
    return bytes(result)


def _close(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


class BrowserConnectionProxy:
    def __init__(
        self, resolve: Callable[[str, int, str], Sequence[str]],
    ) -> None:
        self._resolve = resolve
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._policy: str | None = None
        self._generation = 0
        self._connection_sequence = 0
        self._failures: deque[dict] = deque(maxlen=MAX_FAILURE_RECORDS)
        self._failures_dropped = 0
        self._sockets: set[socket.socket] = set()
        self._workers: set[threading.Thread] = set()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._thread = threading.Thread(
            target=self._accept, name="ar-browser-proxy", daemon=True,
        )
        try:
            self._listener.bind(("127.0.0.1", 0))
            self._listener.listen(MAX_CONNECTIONS)
            self._listener.settimeout(0.2)
            self.port = self._listener.getsockname()[1]
            self._thread.start()
        except BaseException:
            self._listener.close()
            raise

    @property
    def server(self) -> str:
        return f"socks5://127.0.0.1:{self.port}"

    def set_policy(self, policy: str) -> None:
        if policy not in {"public", "private_exact", "unrestricted"}:
            raise ValueError("browser proxy policy is unsupported")
        with self._lock:
            if policy == self._policy:
                return
            self._policy = policy
            self._generation += 1
            sockets = tuple(self._sockets)
        # A previous private page must not keep its connections in public mode.
        for sock in sockets:
            _close(sock)

    def failure_journal(self, *, clear: bool = False) -> dict:
        """Connection observations, never an inferred navigation failure cause."""
        with self._lock:
            result = {"entries": [dict(row) for row in self._failures],
                      "dropped": self._failures_dropped}
            if clear:
                self._failures.clear()
                self._failures_dropped = 0
            return result

    def _record_failure(self, connection_id, generation, policy, phase, host, port, reason=None) -> None:
        # SOCKS host text is untrusted. Retain only its exact normalized digest,
        # never exception messages, credentials, URLs, raw hostnames or addresses.
        target = (hashlib.sha256((host.lower().rstrip(".") + ":" + str(port)).encode("ascii")).hexdigest()
                  if host is not None and port is not None else None)
        row = {"connection_id": connection_id,
               "policy_generation": generation, "policy": policy, "phase": phase,
               "target_sha256": target, "port": port,
               "at_unix_ms": int(time.time() * 1000)}
        if phase == "address_admission_failed" and isinstance(reason, str) and reason in _ADMISSION_REASONS:
            row["admission_reason"] = reason
        with self._lock:
            if len(self._failures) == self._failures.maxlen:
                self._failures_dropped += 1
            self._failures.append(row)

    def _at_capacity(self) -> bool:
        with self._lock:
            self._workers = {worker for worker in self._workers if worker.is_alive()}
            return len(self._workers) >= MAX_CONNECTIONS

    def _accept(self) -> None:
        waiting_since: float | None = None
        while not self._stopped.is_set():
            if self._at_capacity():
                # Leave new connections queued in the listen backlog instead of
                # accepting and closing them; refuse one only after a bounded wait.
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(self._listener, selectors.EVENT_READ)
                        pending = selector.select(0.05)
                except (OSError, ValueError):
                    break
                if not pending:
                    waiting_since = None
                    continue
                now = time.monotonic()
                if waiting_since is None:
                    waiting_since = now
                if now - waiting_since < ADMISSION_WAIT_SECONDS:
                    self._stopped.wait(0.05)
                    continue
            waiting_since = None
            try:
                client, _address = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self._workers = {worker for worker in self._workers if worker.is_alive()}
                if self._stopped.is_set() or len(self._workers) >= MAX_CONNECTIONS:
                    _close(client)
                    continue
                self._connection_sequence += 1
                worker = threading.Thread(
                    target=self._serve,
                    args=(client, self._policy, self._generation, self._connection_sequence),
                    name="ar-browser-connection", daemon=True,
                )
                self._sockets.add(client)
                self._workers.add(worker)
                try:
                    worker.start()
                except RuntimeError:
                    self._workers.discard(worker)
                    self._sockets.discard(client)
                    _close(client)

    def _current(self, generation: int) -> bool:
        with self._lock:
            return not self._stopped.is_set() and generation == self._generation

    def _connect(self, addresses: Sequence[str], port: int, generation: int) -> socket.socket:
        if not addresses or len(addresses) > 32:
            raise OSError("browser target address count is invalid")
        # Parse the complete set before connecting, including any fallback address.
        ips = tuple(ipaddress.ip_address(address) for address in addresses)
        deadline = time.monotonic() + CONNECT_SECONDS
        for address in ips:
            if not self._current(generation) or time.monotonic() >= deadline:
                break
            try:
                upstream = socket.socket(
                    socket.AF_INET6 if address.version == 6 else socket.AF_INET,
                    socket.SOCK_STREAM,
                )
            except OSError:
                continue
            with self._lock:
                if self._stopped.is_set() or generation != self._generation:
                    upstream.close()
                    break
                self._sockets.add(upstream)
            try:
                upstream.settimeout(min(1.5, max(0.001, deadline - time.monotonic())))
                # Numeric sockaddr only: no getaddrinfo/create_connection on a hostname.
                target = (str(address), port, 0, 0) if address.version == 6 else (str(address), port)
                upstream.connect(target)
                if not self._current(generation):
                    raise OSError("browser connection policy changed")
                return upstream
            except OSError:
                with self._lock:
                    self._sockets.discard(upstream)
                _close(upstream)
        raise OSError("no checked browser address connected")

    def _serve(self, client: socket.socket, policy: str | None, generation: int, connection_id: int) -> None:
        upstream = None
        connected = False
        host = port = None
        phase = "handshake_failed"
        try:
            deadline = time.monotonic() + HANDSHAKE_SECONDS

            def read(size: int) -> bytes:
                return _receive(client, size, deadline)

            version, count = read(2)
            if version != 5 or not 1 <= count <= 16:
                raise OSError("browser proxy authentication header is invalid")
            if 0 not in read(count):
                client.sendall(b"\x05\xff")
                return
            client.sendall(b"\x05\x00")
            version, command, reserved, kind = read(4)
            if (version, command, reserved) != (5, 1, 0):
                raise OSError("browser proxy only supports TCP CONNECT")
            if kind == 1:
                host = str(ipaddress.IPv4Address(read(4)))
            elif kind == 4:
                host = str(ipaddress.IPv6Address(read(16)))
            elif kind == 3:
                size = read(1)[0]
                if not size:
                    raise OSError("browser proxy hostname is empty")
                host = read(size).decode("ascii")
            else:
                raise OSError("browser proxy address type is unsupported")
            port = struct.unpack("!H", read(2))[0]
            phase = "inactive_policy"
            if policy is None or not port or not self._current(generation):
                raise OSError("browser proxy connection is no longer active")
            phase = "address_admission_failed"
            addresses = self._resolve(host, port, policy)
            phase = "connect_failed"
            upstream = self._connect(addresses, port, generation)
            client.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
            connected = True
            phase = "relay_failed"
            self._relay(client, upstream, generation)
        except Exception as exc:
            if self._stopped.is_set():
                phase = "proxy_stopped"
            elif not self._current(generation):
                phase = "policy_changed"
            reason = exc.admission_reason if isinstance(exc, BrowserAddressAdmissionError) else None
            self._record_failure(connection_id, generation, policy, phase, host, port, reason)
            if not connected:
                try:
                    client.sendall(b"\x05\x02\x00\x01\x00\x00\x00\x00\x00\x00")
                except OSError:
                    pass
        finally:
            for sock in (client, upstream):
                if sock is not None:
                    _close(sock)
                    with self._lock:
                        self._sockets.discard(sock)

    def _relay(
        self, client: socket.socket, upstream: socket.socket, generation: int,
        *, idle_timeout: float | None = None, half_close_timeout: float | None = None,
    ) -> None:
        """Relay both directions until both close, the policy changes or a deadline passes.

        The relay ends (the caller closes both sockets) after ``idle_timeout``
        seconds without traffic, or ``half_close_timeout`` seconds without
        traffic once either side has closed, so a stalled peer cannot hold a
        connection slot indefinitely.
        """
        idle_limit = IDLE_TIMEOUT_SECONDS if idle_timeout is None else idle_timeout
        half_close_limit = (HALF_CLOSE_TIMEOUT_SECONDS if half_close_timeout is None
                            else half_close_timeout)
        peers = {client: upstream, upstream: client}
        buffers = {client: bytearray(), upstream: bytearray()}
        readable = set(peers)
        write_closed: set[socket.socket] = set()
        last_activity = time.monotonic()
        for sock in peers:
            sock.setblocking(False)
        with selectors.DefaultSelector() as selector:
            registered = {}
            while self._current(generation):
                limit = idle_limit if len(readable) == len(peers) else min(idle_limit, half_close_limit)
                remaining = last_activity + limit - time.monotonic()
                if remaining <= 0:
                    return
                for source, target in peers.items():
                    if source not in readable and not buffers[target] and target not in write_closed:
                        try:
                            target.shutdown(socket.SHUT_WR)
                        except OSError:
                            pass
                        write_closed.add(target)
                reads = [sock for sock in readable if len(buffers[peers[sock]]) < BUFFER_BYTES]
                writes = [sock for sock, data in buffers.items() if data]
                if not reads and not writes:
                    return
                for sock in peers:
                    events = ((selectors.EVENT_READ if sock in reads else 0)
                              | (selectors.EVENT_WRITE if sock in writes else 0))
                    previous = registered.get(sock, 0)
                    if events == previous:
                        continue
                    if previous and events:
                        selector.modify(sock, events)
                    elif previous:
                        selector.unregister(sock)
                    else:
                        selector.register(sock, events)
                    registered[sock] = events
                ready = selector.select(min(0.2, remaining))
                ready_read = [key.fileobj for key, mask in ready if mask & selectors.EVENT_READ]
                ready_write = [key.fileobj for key, mask in ready if mask & selectors.EVENT_WRITE]
                for sock in ready_read:
                    target = peers[sock]
                    try:
                        data = sock.recv(BUFFER_BYTES - len(buffers[target]))
                    except BlockingIOError:
                        continue
                    last_activity = time.monotonic()
                    if data:
                        buffers[target].extend(data)
                    else:
                        readable.discard(sock)
                for sock in ready_write:
                    try:
                        size = sock.send(buffers[sock])
                    except BlockingIOError:
                        continue
                    if size == 0:
                        raise OSError("browser connection closed while writing")
                    del buffers[sock][:size]
                    last_activity = time.monotonic()

    def close(self, timeout: float = 5.0) -> bool:
        self._stopped.set()
        self._listener.close()
        with self._lock:
            sockets = tuple(self._sockets)
            workers = (self._thread, *self._workers)
        for sock in sockets:
            _close(sock)
        deadline = time.monotonic() + timeout
        for worker in workers:
            worker.join(max(0, deadline - time.monotonic()))
        return not any(worker.is_alive() for worker in workers)
