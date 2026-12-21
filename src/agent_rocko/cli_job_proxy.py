"""Source291 (Phase 1, fix 1): a CLI job's only way out. It's an HTTP proxy on a Unix socket bound into the job.

The job has its own network namespace, so 127.0.0.1 inside it is not AR's. AR's server, local engines, the LM
Studio relay and anything added later stay out of reach. The gate inside forwards 127.0.0.1:PROXY_PORT to this
socket, and the CLI finds it through the *_PROXY variables. A tool that ignores them has no network: it fails
closed.

Each request names a host. The proxy resolves it itself, checks every resolved address, and connects to an
address it checked, so DNS rebinding can't get through. Only public addresses on ports 443 and 80 are allowed.
In "allowlist" mode, only the listed hosts are. Each refusal is recorded.

It also shows how a job's waits on the model are going. `signal()` reports open upstream connections, bytes
received and the last time they arrived. Nothing here reads request or response contents beyond an HTTP head.
"""
from __future__ import annotations

import ipaddress
import os
import selectors
import socket
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from .log_failure_note import note_failure

ALLOWED_PORTS = frozenset({80, 443})
MAX_HEAD_BYTES = 16 * 1024
MAX_CONNECTIONS = 64
HEAD_TIMEOUT_SECONDS = 30.0
CONNECT_TIMEOUT_SECONDS = 15.0
CHUNK = 64 * 1024
MAX_RECORDS = 512
# One grace period per session, shared by concurrent and successive startup requests.
CATALOG_GRACE_SECONDS = 1.0
_BLOCKED_V6 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"),
               ipaddress.ip_network("2002::/16"), ipaddress.ip_network("2001::/32"))


def address_refusal(value: str, extra_blocked: frozenset[str] = frozenset()) -> str | None:
    """Why this address may not be reached from a job, or None for a public address."""
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return "not_an_address"
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if str(address) in extra_blocked:
        return "host_address"
    if address.is_loopback:
        return "loopback"
    if address.is_unspecified or address.is_multicast or address.is_reserved:
        return "special"
    if address.is_link_local:
        return "link_local"
    if address.version == 6 and any(address in network for network in _BLOCKED_V6):
        return "tunnelled"
    if address.is_private or not address.is_global:
        return "private"
    return None


def host_addresses() -> frozenset[str]:
    """The distro's default gateway (the Windows host in WSL NAT) and nameservers: refused even if they look public."""
    found = set()
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            parts = line.split()
            if len(parts) > 2 and parts[1] == "00000000":
                found.add(str(ipaddress.IPv4Address(bytes.fromhex(parts[2])[::-1])))
    except (OSError, ValueError) as noted:
        note_failure("cli_job_proxy.gateway_unread",
                     "The default gateway could not be read; a job's network guard does not block it.",
                     component="cli_job_proxy", error=noted, code="gateway_unread")
    try:
        for line in Path("/etc/resolv.conf").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "nameserver":
                found.add(parts[1])
    except OSError as noted:
        note_failure("cli_job_proxy.nameservers_unread",
                     "The nameservers could not be read; a job's network guard does not block them.",
                     component="cli_job_proxy", error=noted, code="nameservers_unread")
    return frozenset(found)


def _split_target(target: str, default_port: int) -> tuple[str, int]:
    if target.startswith("["):
        host, _, rest = target[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
    else:
        host, _, port = target.rpartition(":") if target.count(":") == 1 else (target, "", "")
    if not host:
        raise ValueError("no host")
    return host.strip().rstrip(".").lower(), int(port) if port else default_port


def host_listed(host: str, entries) -> bool:
    """Exact names only; an entry allows subdomains only when it says so, as "*.example.com" (auditor 203000 item 3:
    ab.chatgpt.com is not chatgpt.com)."""
    host = host.lower().rstrip(".")
    return any(host.endswith(entry[1:]) if entry.startswith("*.") else host == entry for entry in entries)


class JobProxy:
    """One per job. Threads: one accept loop, one per connection. `close()` ends them all."""

    def __init__(self, socket_path: Path, *, mode: str = "public", allowed_hosts: frozenset[str] = frozenset(),
                 on_record: Callable[[dict], None] | None = None, resolver=socket.getaddrinfo,
                 extra_blocked: frozenset[str] | None = None, clock: Callable[[], float] = time.monotonic,
                 model_hosts: frozenset[str] = frozenset(), login_hosts: frozenset[str] = frozenset(),
                 catalog_model_hosts: frozenset[str] | None = None) -> None:
        if mode not in ("public", "allowlist"):
            raise ValueError("proxy mode must be public or allowlist")
        self.socket_path = Path(socket_path)
        self.mode = mode
        self.allowed_hosts = frozenset(host.lower().rstrip(".") for host in allowed_hosts)
        # The CLI's own model and login hosts: only their bytes are model progress (Phase 2).
        self.catalog_ready: threading.Event | None = None
        self.worker_hooks_ready: threading.Event | None = None
        self.worker_hooks_missing = threading.Event()
        self._catalog_deadline: float | None = None
        self._before_catalog: dict[str, int] = {}
        self._held_by_role: dict[str, int] = {}
        self._released_by: dict[str, int] = {}
        self._active_holds: dict[int, tuple[str, float]] = {}
        self._max_hold_ms: dict[str, int] = {}
        self.login_hosts = login_hosts
        self.model_hosts = frozenset(host.lower().rstrip(".") for host in model_hosts)
        self.catalog_model_hosts = self.model_hosts if catalog_model_hosts is None else catalog_model_hosts
        self.on_record = on_record
        self._resolve = resolver
        self.extra_blocked = host_addresses() if extra_blocked is None else extra_blocked
        self._clock = clock
        self._lock = threading.Lock()
        self._listener: socket.socket | None = None
        self._closed = threading.Event()
        self._sockets: set[socket.socket] = set()
        self.records: deque[dict] = deque(maxlen=MAX_RECORDS)
        self.hosts: dict[str, int] = {}  # host -> connections, for an Internet-off allowlist from real runs
        self.open = 0
        self.bytes_up = 0
        self.bytes_down = 0
        self.refused = 0
        self.last_receive_at: float | None = None
        self.model_receive_at: float | None = None  # Bytes from a model host only.
        self.refusal_counts: dict[str, dict[str, int]] = {}  # host -> reason -> count
        self.last_close_at: float | None = None
        self.opened_total = 0

    # Lifecycle -------------------------------------------------------------------------------------------
    def start(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        listener.listen(MAX_CONNECTIONS)
        listener.settimeout(0.5)
        self._listener = listener
        threading.Thread(target=self._accept_loop, name="ar-job-proxy", daemon=True).start()

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            sockets = list(self._sockets)
            self._sockets.clear()
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)  # Wake a relay blocked on socket I/O in another thread.
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
        try:
            self.socket_path.unlink()
        except OSError:
            pass

    def signal(self) -> dict:
        with self._lock:
            return {"open": self.open, "bytes_up": self.bytes_up, "bytes_down": self.bytes_down,
                    "last_receive_at": self.last_receive_at, "model_receive_at": self.model_receive_at,
                    "last_close_at": self.last_close_at,
                    "refused": self.refused, "opened_total": self.opened_total}

    def discovery_evidence(self) -> dict:
        with self._lock:
            durations = self._max_hold_ms.copy()
            now = self._clock()
            for role, started in self._active_holds.values():
                durations[role] = max(durations.get(role, 0), round(1000 * (now - started)))
            return {"before_list": dict(self._before_catalog), "held": dict(self._held_by_role),
                    "released": dict(self._released_by), "still_held": len(self._active_holds), "max_hold_ms": durations}

    def _await_catalog(self, host: str) -> None:
        ready = self.catalog_ready
        if ready is None or ready.is_set():
            return
        role = "sign-in" if host in self.login_hosts else "model" if host_listed(host, self.catalog_model_hosts) else "other"
        with self._lock:
            if ready.is_set():
                return
            self._before_catalog[role] = self._before_catalog.get(role, 0) + 1
            if role != "model":
                return
            started = self._clock()
            if self._catalog_deadline is None:
                self._catalog_deadline = started + CATALOG_GRACE_SECONDS
            remaining = self._catalog_deadline - started
            if remaining <= 0:
                return
            self._held_by_role[role] = self._held_by_role.get(role, 0) + 1
            worker = threading.get_ident()
            self._active_holds[worker] = (role, started)
        released_by = "list_delivered" if ready.wait(remaining) else "grace_expired"
        with self._lock:
            del self._active_holds[worker]
            self._released_by[released_by] = self._released_by.get(released_by, 0) + 1
            elapsed_ms = round(1000 * (self._clock() - started))
            self._max_hold_ms[role] = max(self._max_hold_ms.get(role, 0), elapsed_ms)

    # Internals -------------------------------------------------------------------------------------------
    def _record(self, row: dict) -> None:
        self.records.append(row)
        if self.on_record is not None:
            try:
                self.on_record(row)
            except Exception:
                pass

    def _track(self, sock: socket.socket) -> bool:
        with self._lock:
            if self._closed.is_set():
                return False
            self._sockets.add(sock)
            return True

    def _untrack(self, sock: socket.socket) -> None:
        with self._lock:
            self._sockets.discard(sock)
        try:
            sock.close()
        except OSError:
            pass

    def _accept_loop(self) -> None:
        while not self._closed.is_set():
            try:
                client, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self._lock:
                busy = len(self._sockets) >= 2 * MAX_CONNECTIONS
            if busy or not self._track(client):
                client.close()
                continue
            threading.Thread(target=self._serve, args=(client,), name="ar-job-proxy-conn", daemon=True).start()

    def _refuse(self, client: socket.socket, host: str, port: int | None, reason: str) -> None:
        with self._lock:
            self.refused += 1
            reasons = self.refusal_counts.setdefault(host[:253], {}) if (
                host[:253] in self.refusal_counts or len(self.refusal_counts) < MAX_RECORDS) else None
            if reasons is not None:
                reasons[reason] = reasons.get(reason, 0) + 1
        self._record({"outcome": "refused", "reason": reason, "host": host[:253], "port": port})
        try:
            client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        except OSError:
            pass

    def _read_head(self, client: socket.socket) -> tuple[bytes, bytes]:
        client.settimeout(HEAD_TIMEOUT_SECONDS)
        data = b""
        while True:
            sep = data.find(b"\r\n\r\n")
            if sep != -1:
                if sep + 4 > MAX_HEAD_BYTES:
                    raise ValueError("request head too large")
                return data[:sep], data[sep + 4 :]
            if len(data) >= MAX_HEAD_BYTES:
                raise ValueError("request head too large")
            chunk = client.recv(4096)
            if not chunk:
                raise ValueError("closed before a request")
            data += chunk

    def is_model_host(self, host: str) -> bool:
        return host_listed(host, self.model_hosts)

    def _host_allowed(self, host: str) -> bool:
        if self.mode == "public":
            return True
        return host_listed(host, self.allowed_hosts)

    def _connect(self, host: str, port: int) -> tuple[socket.socket | None, str | None, str | None]:
        if port not in ALLOWED_PORTS:
            return None, None, "port"
        if not self._host_allowed(host):
            return None, None, "not_on_allowlist"
        literal = address_refusal(host, self.extra_blocked)
        if literal != "not_an_address":  # An address given directly.
            if literal is not None:
                return None, host, literal
            candidates = [host]
        else:
            try:
                infos = self._resolve(host, port, type=socket.SOCK_STREAM)
            except (OSError, UnicodeError) as noted:
                note_failure("cli_job_proxy.host_lookup_failed",
                             "A host a job asked for could not be looked up; the job's connection was refused.",
                             component="cli_job_proxy", error=noted, code="host_unresolved")
                return None, None, "unresolved"
            candidates, reasons = [], []
            for info in infos:
                address = info[4][0]
                reason = address_refusal(address, self.extra_blocked)
                if reason is None:
                    if address not in candidates:
                        candidates.append(address)
                else:
                    reasons.append(reason)
            if not candidates:
                return None, None, reasons[0] if reasons else "unresolved"
        last = "unreachable"
        for address in candidates:  # Only addresses that passed the check; never the name again.
            if self._closed.is_set():
                return None, None, "closed"
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            upstream = socket.socket(family, socket.SOCK_STREAM)
            if not self._track(upstream):
                upstream.close()
                return None, None, "closed"
            upstream.settimeout(CONNECT_TIMEOUT_SECONDS)
            try:
                upstream.connect((address, port))
                return upstream, address, None
            except OSError:
                self._untrack(upstream)
                if self._closed.is_set():
                    return None, None, "closed"
                last = "unreachable"
        note_failure("cli_job_proxy.host_connect_failed",
                     "No address of a host a job asked for could be reached; the job's connection was refused.",
                     component="cli_job_proxy", code="host_unreachable", attempts=len(candidates))
        return None, None, last

    def _serve(self, client: socket.socket) -> None:
        upstream = None
        host, port = "", None
        try:
            head, rest = self._read_head(client)
            line, _, header_block = head.partition(b"\r\n")
            parts = line.decode("latin-1").split()
            if len(parts) != 3:
                raise ValueError("bad request line")
            method, target, version = parts
            if method == "CONNECT":
                host, port = _split_target(target, 443)
                forward = b""
            else:
                if not target.lower().startswith("http://"):
                    raise ValueError("only CONNECT or absolute http requests")
                authority, slash, path = target[7:].partition("/")
                host, port = _split_target(authority, 80)
                kept = [h for h in header_block.split(b"\r\n") if h and not h.lower().startswith(
                    (b"proxy-connection:", b"connection:", b"proxy-authorization:"))]
                forward = (f"{method} /{path if slash else ''} {version}\r\n".encode("latin-1")
                           + b"".join(h + b"\r\n" for h in kept) + b"Connection: close\r\n\r\n" + rest)
            # A model authority can also serve startup requests. MCP discovery may depend on their replies.
            upstream, address, reason = self._connect(host, port)
            if upstream is None:
                if not self._closed.is_set():
                    self._refuse(client, host, port, reason)
                return
            if not self._track(upstream):
                return
            # No request bytes have crossed the upstream socket. Only a permitted,
            # reachable model destination can spend the session's discovery grace.
            self._await_catalog(host)
            if self._closed.is_set():
                return
            # Older standalone runtimes can silently ignore an unsupported hooks file.
            # Require their startup callback before passing traffic other than a dedicated TLS login.
            if (self.worker_hooks_ready is not None and (self.worker_hooks_missing.is_set() or not self.worker_hooks_ready.is_set())
                    and not (method == "CONNECT" and port == 443 and host in self.login_hosts)):
                self.worker_hooks_missing.set()
                self._refuse(client, host, port, "catalog_hooks_missing")
                return
            with self._lock:
                self.open += 1
                self.opened_total += 1
                self.hosts[host] = self.hosts.get(host, 0) + 1
            started = self._clock()
            first, up, down = 0, 0, 0
            try:
                if method == "CONNECT":
                    client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                    if rest:
                        upstream.sendall(rest)
                        first = len(rest)
                else:
                    upstream.sendall(forward)
                    first = len(forward)  # Source292: a forwarded request's head and body count as sent.
                up, down = self._pipe(client, upstream, model=self.is_model_host(host))
            finally:
                # Source292: a send that fails still ends the connection in the count; it never stays "open".
                up += first
                self._record({"outcome": "closed", "host": host[:253], "port": port, "address": address,
                              "bytes_up": up, "bytes_down": down, "seconds": round(self._clock() - started, 3)})
                with self._lock:
                    self.open -= 1
                    self.bytes_up += first
                    self.last_close_at = self._clock()
        except (OSError, ValueError, UnicodeError) as error:
            if upstream is None and not self._closed.is_set():
                # A client that simply went away (a reset, or closing before it sent a request) is not a failure.
                if not isinstance(error, ConnectionError) and error.args[:1] != ("closed before a request",):
                    note_failure("cli_job_proxy.request_failed",
                                 "A request from a job could not be read or answered; "
                                 "the job's connection was refused.",
                                 component="cli_job_proxy", error=error,
                                 code="bad_request" if isinstance(error, ValueError) else "client_error")
                self._refuse(client, host, port, "bad_request" if isinstance(error, ValueError) else "client_error")
        finally:
            if upstream is not None:
                self._untrack(upstream)
            self._untrack(client)

    def _pipe(self, client: socket.socket, upstream: socket.socket, *, model: bool = False) -> tuple[int, int]:
        client.settimeout(None)
        upstream.settimeout(None)
        selector = selectors.DefaultSelector()
        selector.register(client, selectors.EVENT_READ, upstream)
        selector.register(upstream, selectors.EVENT_READ, client)
        open_sides, up, down = 2, 0, 0
        try:
            while open_sides and not self._closed.is_set():
                for key, _ in selector.select(timeout=1.0):
                    source, target = key.fileobj, key.data
                    try:
                        chunk = source.recv(CHUNK)
                    except OSError:
                        chunk = b""
                    if not chunk:
                        selector.unregister(source)
                        open_sides -= 1
                        try:
                            target.shutdown(socket.SHUT_WR)
                        except OSError:
                            pass
                        continue
                    target.sendall(chunk)
                    if source is upstream:
                        down += len(chunk)
                        with self._lock:
                            self.bytes_down += len(chunk)
                            self.last_receive_at = self._clock()
                            if model:
                                self.model_receive_at = self.last_receive_at
                    else:
                        up += len(chunk)
                        with self._lock:
                            self.bytes_up += len(chunk)
        except OSError:
            pass
        finally:
            selector.close()
        return up, down
