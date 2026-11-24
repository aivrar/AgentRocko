"""One product-owned bridge from WSL to Windows LM Studio loopback.

The optional Windows Python interpreter is an explicit host-tool dependency.
Only this packaged standard-library helper is executed. Parent EOF owns its
lifetime; no persistent port proxy or firewall setting is installed.
"""

from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import selectors
import socket
import subprocess
import sys
import threading
import time


def wsl_default_route(route_text):
    candidates = []
    for line in route_text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8 or fields[1] != "00000000" or not int(fields[3], 16) & 2:
            continue
        gateway = socket.inet_ntoa(int(fields[2], 16).to_bytes(4, "little"))
        address = ipaddress.IPv4Address(gateway)
        if not address.is_private or address.is_unspecified or address.is_loopback:
            continue
        candidates.append((int(fields[6]), gateway))
    if not candidates:
        raise RuntimeError("No private WSL default gateway was found")
    candidates.sort()
    if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
        raise RuntimeError("WSL has ambiguous default gateways")
    return candidates[0][1]


class LMStudioWindowsBridge:
    participant_id = "lm-studio-loopback-bridge"

    def __init__(self, windows_python, target_port):
        if sys.platform != "linux" or not os.environ.get("WSL_DISTRO_NAME"):
            raise RuntimeError("Windows loopback bridging requires WSL")
        self.python = Path(windows_python).resolve(strict=True)
        if not self.python.is_file() or self.python.suffix.lower() != ".exe":
            raise ValueError("Windows Python must be an explicit executable path")
        with self.python.open("rb") as executable:
            if executable.read(2) != b"MZ":
                raise ValueError("Windows Python is not a Windows executable")
        if type(target_port) is not int or not 1 <= target_port <= 65535:
            raise ValueError("LM Studio loopback port is invalid")
        self.target_port = target_port
        self._lock = threading.RLock()
        self._process = None
        self._endpoint = None
        self._closed = False
        self.windows_pid = None

    def endpoint(self):
        return self.endpoint_with_control(check_active=lambda: None, deadline=float('inf'))

    def endpoint_with_control(self, *, check_active, deadline):
        """Use the caller's existing clock; retain child ownership during cleanup.

        Closing stdin and confirming the child has stopped can still take up to
        25 seconds during Windows adapter discovery. No capacity is released by
        this bridge, and a child whose stop is unconfirmed remains recorded.
        """
        def check():
            check_active()
            if time.monotonic() >= deadline:
                raise TimeoutError('LM Studio bridge startup exceeded its caller deadline')

        while True:
            check()
            if self._lock.acquire(timeout=min(0.05, max(0.001, deadline - time.monotonic()))):
                break
        try:
            check()
            if self._closed:
                raise RuntimeError("LM Studio transport has stopped")
            if self._process is not None and self._process.poll() is None:
                if self._endpoint is None:
                    raise RuntimeError("LM Studio bridge startup is unconfirmed; cleanup required before reuse")
                return self._endpoint
            self._close_process()
            check()
            gateway = wsl_default_route(Path("/proc/net/route").read_text())
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                # Choosing a source address sends no UDP datagram.
                probe.connect((gateway, self.target_port))
                peer = probe.getsockname()[0]
            helper = Path(__file__).with_name("windows_loopback_relay.py").resolve(strict=True)
            try:
                translated = subprocess.run(["wslpath", "-w", str(helper)], capture_output=True,
                    timeout=min(5, max(0.001, deadline - time.monotonic())),
                    check=True).stdout.decode().strip()
            except subprocess.TimeoutExpired:
                check()
                raise TimeoutError('LM Studio bridge helper path translation timed out') from None
            check()
            if not translated or "\n" in translated or len(translated) > 4096:
                raise RuntimeError("Invalid Windows helper source path")
            # WSL interop forwards the pipes and waits for the Windows child.
            # This is one control-plane helper, independent of model residency.
            self._process = subprocess.Popen(
                [str(self.python), translated, "--peer", peer, "--target-port", str(self.target_port)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            try:
                ready = self._read_ready(check_active=check, deadline=deadline)
                if (ready.get("host") != gateway or ready.get("target_port") != self.target_port
                        or type(ready.get("port")) is not int or not 1 <= ready["port"] <= 65535):
                    raise RuntimeError("LM Studio bridge returned an unexpected binding")
                self._endpoint = f"http://{gateway}:{ready['port']}"
                self.windows_pid = ready.get("pid")
                return self._endpoint
            except BaseException:
                self._close_process()
                raise
        finally:
            self._lock.release()

    def _read_ready(self, *, check_active=lambda: None, deadline=float('inf')):
        process = self._process
        descriptor = process.stdout.fileno()
        os.set_blocking(descriptor, False)
        data = bytearray()
        deadline = min(deadline, time.monotonic() + 30)
        with selectors.DefaultSelector() as selector:
            selector.register(descriptor, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                check_active()
                if not selector.select(min(0.25, max(0, deadline - time.monotonic()))):
                    continue
                chunk = os.read(descriptor, 4096)
                if not chunk:
                    raise RuntimeError("LM Studio bridge exited before becoming ready")
                data.extend(chunk)
                if len(data) > 4096:
                    raise RuntimeError("LM Studio bridge readiness exceeded its size limit")
                if b"\n" in data:
                    check_active()
                    return json.loads(data.split(b"\n", 1)[0])
        check_active()
        raise TimeoutError("LM Studio bridge did not become ready within 30 seconds")

    def _close_process(self):
        process = self._process
        if process is None:
            return
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()
        # Includes the helper's bounded Windows adapter discovery on startup.
        # Never kill an unrelated Windows process by name or reused PID.
        process.wait(timeout=25)
        if process.stdout is not None:
            process.stdout.close()
        self._process = None
        self._endpoint = None
        self.windows_pid = None

    def stop(self):
        with self._lock:
            self._close_process()
            self._closed = True
            return {"stopped": True, "owned_helpers": 0}
