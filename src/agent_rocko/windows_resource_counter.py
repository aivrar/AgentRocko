"""One owned WSL-to-Windows counter process; every request takes a fresh sample."""
from __future__ import annotations

import atexit
import os
import selectors
import subprocess
import threading
import time


START_LIMIT_SECONDS = 60  # Past this a start has hung. A busy host can take most of it.


class CounterProcessFailure(RuntimeError):
    def __init__(self, kind):
        self.kind = kind
        super().__init__('Windows counter process failed: ' + kind)


class WindowsCounterProcess:
    """Fixed caller-supplied program, numeric protocol, bounded output, no retries.

    Used only on POSIX/WSL. Windows and native Linux retain their own observers.
    An idle child exits itself; stdin EOF also ends it when the owning app exits.
    """
    def __init__(self, arguments, *, timeout=4, max_bytes=16384, ready_line=None):
        if os.name != 'posix':
            raise RuntimeError('Windows counter bridge requires WSL pipes')
        self.arguments = tuple(arguments)
        self.timeout = timeout
        self.max_bytes = max_bytes
        if ready_line is not None and (type(ready_line) is not bytes or not 1 <= len(ready_line) <= 64
                or not ready_line.isascii() or b'\n' in ready_line or b'\r' in ready_line):
            raise ValueError('Invalid Windows counter readiness marker')
        self.ready_line = ready_line
        self._ready = False
        self._ready_buffer = bytearray()
        self._last_response = None
        self._owner_pid = os.getpid()
        self._process = None
        self._started_at = None
        self._sequence = 0
        self._lock = threading.Lock()
        self._cleanup_failed = False
        self._closed = False
        atexit.register(self.close)

    def _check_owner(self):
        if os.getpid() != self._owner_pid:
            # A forked child must not signal a process owned by its parent.
            raise RuntimeError('Windows counter process belongs to another process')

    def _discard(self, primary):
        # A late response must never become the next request's sample.
        try:
            self._close_locked()
        except Exception as cleanup:
            primary.add_note('Windows counter cleanup also failed: ' + type(cleanup).__name__)

    def _read_line_locked(self, deadline, buffer=None):
        response = bytearray() if buffer is None else buffer
        with selectors.DefaultSelector() as selector:
            selector.register(self._process.stdout, selectors.EVENT_READ)
            while True:
                if b'\n' in response:
                    line, trailing = bytes(response).split(b'\n', 1)
                    response.clear()
                    if trailing:
                        raise ValueError('Windows counter response identity mismatch')
                    return line.rstrip(b'\r')
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise CounterProcessFailure('timeout')
                if time.monotonic() >= deadline:
                    raise CounterProcessFailure('timeout')
                chunk = os.read(self._process.stdout.fileno(), min(4096, self.max_bytes + 1 - len(response)))
                if not chunk:
                    raise CounterProcessFailure('exit')
                response.extend(chunk)
                if len(response) > self.max_bytes:
                    raise CounterProcessFailure('output_limit')

    def _ensure_ready_locked(self, deadline):
        if self._closed:
            raise RuntimeError('Windows counter process is closed')
        if self._cleanup_failed:
            self._close_locked()
        if self._process is not None and (self._process.poll() is not None
                or (self.ready_line is not None and self._last_response is not None
                    and time.monotonic() - self._last_response >= 110)):
            # The fixed session exits at 120s idle. Recycle before its final
            # ten seconds so an about-to-exit child cannot swallow a request.
            self._close_locked()
        if self._process is None:
            self._started_at = time.monotonic()
            self._process = subprocess.Popen(self.arguments, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, close_fds=True)
            os.set_blocking(self._process.stdout.fileno(), False)
            os.set_blocking(self._process.stdin.fileno(), False)
        if self.ready_line is not None and not self._ready:
            if self._read_line_locked(deadline, self._ready_buffer) != self.ready_line:
                raise ValueError('Windows counter readiness identity mismatch')
            self._ready = True
            self._last_response = time.monotonic()

    def ensure_ready(self):
        """Prepare the fixed program without requesting or reusing any sample."""
        self._check_owner()
        if not self._lock.acquire(blocking=False):
            raise RuntimeError('Windows counter query is already in progress')
        try:
            self._ensure_ready_locked(time.monotonic() + self.timeout)
        except BaseException as primary:
            # A slow start isn't a failed one: killing it and starting over never finishes on a busy host.
            if not (isinstance(primary, CounterProcessFailure) and primary.kind == 'timeout'
                    and time.monotonic() - self._started_at < START_LIMIT_SECONDS):
                self._discard(primary)
            raise
        finally:
            self._lock.release()

    def query(self):
        self._check_owner()
        if not self._lock.acquire(blocking=False):
            raise RuntimeError('Windows counter query is already in progress')
        deadline = time.monotonic() + self.timeout
        try:
            self._ensure_ready_locked(deadline)
            if self.ready_line is not None:
                # Startup preparation is bounded separately. Only this request's
                # fresh numeric sample belongs to the collection budget.
                deadline = time.monotonic() + self.timeout
            self._sequence += 1
            token = str(self._sequence).encode('ascii')
            if time.monotonic() >= deadline:
                raise CounterProcessFailure('timeout')
            if os.write(self._process.stdin.fileno(), token + b'\n') != len(token) + 1:
                raise CounterProcessFailure('exit')
            line = self._read_line_locked(deadline)
            prefix, separator, body = line.partition(b'\t')
            if not separator or prefix != token:
                raise ValueError('Windows counter response identity mismatch')
            self._last_response = time.monotonic()
            return body
        except BaseException as primary:
            self._discard(primary)
            raise
        finally:
            self._lock.release()

    def _close_locked(self):
        self._ready = False
        self._ready_buffer.clear()
        self._last_response = None
        process = self._process
        if process is None:
            return
        self._cleanup_failed = True
        try:
            if process.stdin is not None:
                process.stdin.close()
            try:
                process.wait(timeout=.5)
            except subprocess.TimeoutExpired:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=1)
        finally:
            if process.poll() is not None:
                if process.stdout is not None:
                    process.stdout.close()
                self._process = None
                self._cleanup_failed = False

    def close(self):
        if os.getpid() != self._owner_pid:
            # Close only this fork's inherited pipe handles, never the owner.
            if self._process is not None:
                self._process.stdin.close()
                self._process.stdout.close()
                self._process = None
            atexit.unregister(self.close)
            return
        with self._lock:
            self._closed = True
            self._close_locked()
            atexit.unregister(self.close)
