"""Owned, bounded public JavaScript SDK operations on the packaged interpreter."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

from .bounded_json import loads_bounded_json
from .javascript_runtime import verify_javascript_runtime


class PublicSDKError(RuntimeError):
    def __init__(self, message, *, dispatched=False):
        super().__init__(message)
        self.dispatched = dispatched


class LMStudioJavaScriptSDK:
    """No downloads or mutation on construction; cancellation retains uncertainty."""

    def __init__(self, *, node=None):
        self.node = Path(node) if node is not None else verify_javascript_runtime()
        self.worker = Path(__file__).with_name("lm_studio_sdk_worker.cjs")
        vendor = self.worker.parent / "vendor"
        lock = json.loads((vendor / "lmstudio-sdk-2.1.0.json").read_bytes())
        bundle = vendor / "lmstudio-sdk-2.1.0.cjs"
        if (bundle.stat().st_size != lock["bytes"]
                or hashlib.sha256(bundle.read_bytes()).hexdigest() != lock["sha256"]):
            raise RuntimeError("The packaged LM Studio SDK differs from its lock")
        self._slots = threading.BoundedSemaphore(4)
        self._state = threading.RLock()
        self._processes = set()
        self._closing = False

    def _finish(self, process):
        try:
            process.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
        with self._state:
            self._processes.discard(process)

    def stop(self):
        with self._state:
            self._closing = True
            children = tuple(self._processes)
        for process in children:
            self._finish(process)
        return {"stopped": True, "owned_helpers": 0}

    def call(self, operation, endpoint, arguments=None, *, timeout=15,
             cancellation=None, on_progress=None):
        deadline = time.monotonic() + timeout
        dispatched = False

        def check():
            if self._closing:
                raise PublicSDKError("LM Studio SDK is stopping", dispatched=dispatched)
            if cancellation is not None and cancellation.is_set():
                raise PublicSDKError("LM Studio management was cancelled", dispatched=dispatched)
            if time.monotonic() >= deadline:
                raise PublicSDKError("LM Studio management exceeded its deadline", dispatched=dispatched)

        while not self._slots.acquire(timeout=0.05):
            check()
        process = reader = None
        try:
            check()
            payload = json.dumps({"operation": operation, "endpoint": endpoint.rstrip("/") + "/",
                                  **(arguments or {})}, allow_nan=False).encode() + b"\n"
            if len(payload) > 1024 * 1024:
                raise PublicSDKError("SDK request exceeds its bound")
            from .python_environment_use import environment_without_selection
            environment = {k: v for k, v in (environment_without_selection() or os.environ).items()
                           if k not in {"NODE_OPTIONS", "NODE_PATH"}}
            environment.update(WS_NO_BUFFER_UTIL="1", WS_NO_UTF_8_VALIDATE="1")
            with self._state:
                check()
                process = subprocess.Popen([str(self.node), "--max-old-space-size=128", str(self.worker)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    env=environment, **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
                self._processes.add(process)
            # Once bytes may reach the child, a lost reply cannot prove that the
            # remote load was never dispatched. Only its explicit refusal can.
            dispatched = True
            try:
                process.stdin.write(payload)
                process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                raise PublicSDKError(
                    "LM Studio SDK is stopping"
                    if self._closing
                    else f"LM Studio SDK failed to send request: {exc}",
                    dispatched=dispatched,
                ) from exc
            events = queue.Queue(64)
            eof = threading.Event()
            progress_lock = threading.Lock()
            latest_progress = [0, None]
            delivered_progress = 0
            reader_failure = []

            def deliver_progress():
                nonlocal delivered_progress
                with progress_lock:
                    sequence, value = latest_progress
                if sequence != delivered_progress:
                    delivered_progress = sequence
                    if on_progress is not None:
                        on_progress(value)

            def lost_result():
                detail = (f"output reader failed ({reader_failure[0]})" if reader_failure
                          else f"process exit code {process.poll()}")
                return PublicSDKError(f"LM Studio SDK stopped without a result: {detail}", dispatched=dispatched)

            def read():
                total = 0
                try:
                    while line := process.stdout.readline(8 * 1024 * 1024 + 1):
                        total += len(line)
                        if total > 8 * 1024 * 1024:
                            raise ValueError("SDK output exceeds its bound")
                        event = loads_bounded_json(line, max_bytes=8 * 1024 * 1024)
                        if event.get("event") == "progress":
                            # Progress is replaceable telemetry. A slow durable
                            # callback must never block the protocol/result reader.
                            with progress_lock:
                                latest_progress[:] = [latest_progress[0] + 1, event["value"]]
                        else:
                            events.put(event, timeout=1)
                except Exception as error:
                    reader_failure.append(type(error).__name__)
                    try:
                        events.put_nowait({"event": "error", "message": type(error).__name__})
                    except queue.Full:
                        pass
                finally:
                    eof.set()
                    try:
                        events.put_nowait(None)
                    except queue.Full:
                        pass

            reader = threading.Thread(target=read, name="lmstudio-sdk-output", daemon=True)
            reader.start()
            while True:
                check()
                deliver_progress()
                try:
                    event = events.get(timeout=min(0.1, max(0.001, deadline - time.monotonic())))
                except queue.Empty:
                    if not eof.is_set():
                        continue
                    try:
                        event = events.get_nowait()
                    except queue.Empty:
                        raise lost_result() from None
                if event is None:
                    raise lost_result()
                kind = event.get("event")
                if kind == "dispatched":
                    dispatched = True
                elif kind == "progress":
                    if on_progress is not None:
                        on_progress(event["value"])
                elif kind == "error":
                    raise PublicSDKError(event["message"],
                        dispatched=dispatched and event.get("no_effect") is not True)
                elif kind == "result":
                    deliver_progress()
                    if event.get("sdk_version") != "2.1.0":
                        raise PublicSDKError("Unexpected LM Studio SDK version", dispatched=dispatched)
                    return event["result"]
                else:
                    raise PublicSDKError("Unknown SDK response", dispatched=dispatched)
        except OSError as error:
            raise PublicSDKError(f"LM Studio SDK process failed ({type(error).__name__})",
                                 dispatched=dispatched) from error
        finally:
            try:
                if process is not None:
                    self._finish(process)
                if reader is not None:
                    reader.join(timeout=2)
                if process is not None:
                    process.stdout.close()
            finally:
                self._slots.release()
