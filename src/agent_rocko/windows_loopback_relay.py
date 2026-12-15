"""Owned Windows-loopback TCP bridge for a single explicitly selected WSL peer.

The parent holds stdin open. EOF or the lifetime limit closes the listener and
all sockets. No persistent service, firewall change, LAN listener or SDK patch.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import selectors
import socket
import subprocess
import sys
import threading
import time


class LoopbackRelay:
    def __init__(self, listen_address, peer_address, target_port, *, max_connections=32):
        listen = ipaddress.ip_address(listen_address)
        peer = ipaddress.ip_address(peer_address)
        if (listen.version != 4 or peer.version != 4 or not listen.is_private
                or not peer.is_private or listen.is_unspecified or peer.is_unspecified):
            raise ValueError("Relay requires explicit private IPv4 addresses")
        if type(target_port) is not int or not 1 <= target_port <= 65535:
            raise ValueError("Invalid loopback target port")
        if type(max_connections) is not int or not 1 <= max_connections <= 64:
            raise ValueError("Relay connection limit must be between 1 and 64")
        self.peer = str(peer)
        self.target_port = target_port
        self.limit = max_connections
        self.selector = selectors.DefaultSelector()
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind((str(listen), 0))
        self.listener.listen(max_connections)
        self.listener.setblocking(False)
        self.selector.register(self.listener, selectors.EVENT_READ, None)
        self.connections = {}
        self.stop_requested = threading.Event()

    @property
    def address(self):
        return self.listener.getsockname()

    def _close_pair(self, sock):
        state = self.connections.get(sock)
        if state is None:
            return
        for item in (sock, state['peer']):
            self.connections.pop(item, None)
            try:
                self.selector.unregister(item)
            except KeyError:
                pass
            item.close()

    def _interest(self, sock):
        state = self.connections.get(sock)
        if state is None:
            return
        peer_state = self.connections[state['peer']]
        events = (selectors.EVENT_READ if not state['read_closed']
                  and len(peer_state['buffer']) < 256 * 1024 else 0)
        if state['buffer']:
            events |= selectors.EVENT_WRITE
        if events:
            try:
                self.selector.modify(sock, events, state)
            except KeyError:
                self.selector.register(sock, events, state)
        else:
            try:
                self.selector.unregister(sock)
            except KeyError:
                pass

    def run(self, *, lifetime_seconds=21600):
        deadline = float("inf") if lifetime_seconds is None else time.monotonic() + lifetime_seconds
        try:
            while not self.stop_requested.is_set() and time.monotonic() < deadline:
                for key, mask in self.selector.select(0.1):
                    if key.fileobj is self.listener:
                        try:
                            incoming, address = self.listener.accept()
                        except (BlockingIOError, ConnectionAbortedError, ConnectionResetError):
                            continue
                        if address[0] != self.peer or len(self.connections) >= 2 * self.limit:
                            incoming.close()
                            continue
                        try:
                            outgoing = socket.create_connection(('127.0.0.1', self.target_port), timeout=0.5)
                        except OSError:
                            incoming.close()
                            continue
                        for sock, peer in ((incoming, outgoing), (outgoing, incoming)):
                            sock.setblocking(False)
                            state = {'peer': peer, 'buffer': bytearray(),
                                     'read_closed': False, 'write_closed': False}
                            self.connections[sock] = state
                            self.selector.register(sock, selectors.EVENT_READ, state)
                        continue
                    sock = key.fileobj
                    state = self.connections.get(sock)
                    if state is None:
                        continue
                    try:
                        if mask & selectors.EVENT_WRITE:
                            sent = sock.send(state['buffer'])
                            del state['buffer'][:sent]
                        if mask & selectors.EVENT_READ:
                            data = sock.recv(64 * 1024)
                            if not data:
                                state['read_closed'] = True
                            else:
                                self.connections[state['peer']]['buffer'].extend(data)
                        peer = state['peer']
                        peer_state = self.connections[peer]
                        for source, destination, target in ((state, peer_state, peer), (peer_state, state, sock)):
                            if source['read_closed'] and not destination['buffer'] and not destination['write_closed']:
                                target.shutdown(socket.SHUT_WR)
                                destination['write_closed'] = True
                        if state['read_closed'] and peer_state['read_closed'] and not state['buffer'] and not peer_state['buffer']:
                            self._close_pair(sock)
                            continue
                        self._interest(sock)
                        self._interest(state['peer'])
                    except BlockingIOError:
                        continue
                    except OSError:
                        self._close_pair(sock)
        finally:
            for sock in tuple(self.connections):
                self._close_pair(sock)
            self.selector.close()
            self.listener.close()


def discover_wsl_adapter(peer_address):
    """Use Windows' actual WSL adapter, never the WSL DNS nameserver address."""
    if sys.platform != "win32":
        raise RuntimeError("Automatic WSL adapter discovery requires Windows")
    script = (
        "@(Get-NetIPAddress -AddressFamily IPv4 | "
        "Where-Object { $_.InterfaceAlias -like '*WSL*' } | "
        "Select-Object IPAddress,PrefixLength) | ConvertTo-Json -Compress"
    )
    result = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, timeout=20, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if len(result.stdout) > 16384:
        raise RuntimeError("WSL adapter discovery exceeded its response limit")
    addresses = json.loads(result.stdout.decode("utf-8-sig"))
    addresses = [addresses] if isinstance(addresses, dict) else addresses
    peer = ipaddress.IPv4Address(peer_address)
    matches = [item["IPAddress"] for item in addresses if peer in ipaddress.IPv4Network(
        f"{item['IPAddress']}/{item['PrefixLength']}", strict=False)]
    if len(matches) != 1:
        raise RuntimeError("Cannot identify one Windows WSL adapter for this peer")
    return matches[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--listen')
    parser.add_argument('--peer', required=True)
    parser.add_argument('--target-port', type=int, required=True)
    args = parser.parse_args()
    relay = LoopbackRelay(args.listen or discover_wsl_adapter(args.peer), args.peer, args.target_port)

    def parent_lifetime():
        try:
            while sys.stdin.buffer.read(1):
                pass
        finally:
            relay.stop_requested.set()

    threading.Thread(target=parent_lifetime, daemon=True, name='ar-relay-parent').start()
    host, port = relay.address
    print(json.dumps({'host': host, 'port': port, 'target_port': args.target_port, 'pid': os.getpid()}), flush=True)
    # The production parent owns this lifetime through stdin, including abrupt
    # parent exit. Tests may still pass a finite lifetime to run().
    relay.run(lifetime_seconds=None)


if __name__ == '__main__':
    main()
