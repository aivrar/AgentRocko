"""Extract structural diagnostics from a bounded stderr tail without persisting stderr."""
from __future__ import annotations

import errno
import os
import re
import select
import threading

TAIL_BYTES = 600
_ERRNOS = {name for name, value in vars(errno).items() if re.fullmatch(r"E[A-Z0-9]+", name)
           and type(value) is int}


def stderr_summary(data: bytes) -> dict:
    tail = data[-TAIL_BYTES:]
    # One preceding byte distinguishes a complete first line from a clipped identifier.
    complete = tail.partition(b"\n")[2] if len(data) > TAIL_BYTES and data[-TAIL_BYTES-1] != 10 else tail
    lines = complete.decode("utf-8", "replace").splitlines()
    exceptions, frames, symbols = [], [], []
    for line in lines:
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Exit|Interrupt|Warning)|(?:Error|Exception|Exit|Interrupt|Warning))(?=:|$)", line)
        if match and match[1] not in exceptions:
            exceptions.append(match[1])
        frame = re.fullmatch(r'\s*File "([^"]+)", line ([0-9]{1,9})(?:, in .*)?', line)
        if frame:
            name = re.split(r"[/\\]", frame[1])[-1]
            if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.py", name):
                frames.append({"file": name, "line": int(frame[2])})
        for symbol, number in re.findall(r"\b(E[A-Z0-9]+)\b|\[Errno ([0-9]{1,6})\]", line):
            symbol = symbol or errno.errorcode.get(int(number))
            if symbol in _ERRNOS and symbol not in symbols:
                symbols.append(symbol)
    words = complete.lower()
    classifications = (
        ("import_error", ("ImportError", "ModuleNotFoundError"), (), b"no module named"),
        ("permission_denied", ("PermissionError",), ("EACCES", "EPERM"), b"permission denied"),
        ("no_such_file", ("FileNotFoundError",), ("ENOENT",), b"no such file"),
        ("connection_refused", ("ConnectionRefusedError",), ("ECONNREFUSED",), b"connection refused"),
        ("timeout", ("TimeoutError",), ("ETIMEDOUT",), b"timed out"),
        ("syntax_error", ("SyntaxError", "IndentationError", "TabError"), (), b"syntax error"),
    )
    types = {name.split(".")[-1] for name in exceptions}
    classification = next((label for label, names, codes, phrase in classifications
                           if types.intersection(names) or set(symbols).intersection(codes) or phrase in words), "other")
    return {"tail_bytes": len(tail), "exception_types": exceptions, "frames": frames,
            "errno_symbols": symbols, "classification": classification}


class BridgeStderr:
    """A private Linux FIFO drains continuously, including before the watchdog takes its snapshot."""

    def __init__(self, path):
        os.mkfifo(path, 0o600)
        self._fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        try:
            self._tail = b""
            self._lock = threading.Lock()
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, daemon=True, name="bridge-stderr")
            self._thread.start()
        except Exception:
            os.close(self._fd)
            raise

    def _drain(self):
        # Bound work per lock acquisition even if the child floods the pipe.
        for _ in range(16):
            try:
                chunk = os.read(self._fd, 65536)
            except BlockingIOError:
                break
            self._tail = (self._tail + chunk)[-(TAIL_BYTES + 1):]

    def _run(self):
        poll = select.poll()
        poll.register(self._fd, select.POLLIN)
        while not self._stop.is_set():
            if poll.poll(100):
                with self._lock:
                    self._drain()

    def summary(self):
        with self._lock:
            self._drain()
            return stderr_summary(self._tail)

    def close(self):
        self._stop.set()
        self._thread.join()
        os.close(self._fd)
