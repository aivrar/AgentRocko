"""Authenticated private worker for AR's MiniMax Music 3 engine."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from agent_rocko.runtime_limits import raise_nofile_limit
from minimax_music3_runtime import MiniMaxMusic3Runtime


_MAX_BODY = 64 * 1024


class _Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    runtime: MiniMaxMusic3Runtime
    token: str

    def __init__(self, *args, **kwargs):
        self._handler_slots = threading.BoundedSemaphore(4)
        self.effect_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def get_request(self):
        request, address = super().get_request()
        request.settimeout(5)
        return request, address

    def process_request(self, request, client_address):
        if not self._handler_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._handler_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._handler_slots.release()


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def log_message(self, message: str, *args: object) -> None:
        print(f"minimax-worker: {message % args}", flush=True)

    def _authorized(self) -> bool:
        supplied = self.headers.get("X-AR-Worker-Token", "")
        return bool(supplied) and secrets.compare_digest(supplied, self.server.token)

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
        except (ConnectionError, TimeoutError):
            # A failed response transport does not undo completed model work.
            return

    def _body(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0 or length > _MAX_BODY:
            raise ValueError("request body exceeds the worker limit")
        if length == 0:
            return {}
        value = json.loads(self.rfile.read(length))
        if not isinstance(value, dict):
            raise ValueError("request body must be an object")
        return value

    def _dispatch(self, method: str) -> None:
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        effect = method == "POST"
        if effect and not self.server.effect_lock.acquire(blocking=False):
            self._json(409, {"error": "worker_busy", "detail": "Another model operation is still running"})
            return
        try:
            if method == "GET" and self.path == "/health":
                self._json(
                    200,
                    {
                        "status": "ok",
                        "pid": os.getpid(),
                        "python": sys.version.split()[0],
                        "venv": sys.prefix != sys.base_prefix,
                        **self.server.runtime.state(),
                    },
                )
                return
            if method == "POST" and self.path == "/load":
                body = self._body()
                self._json(
                    200,
                    self.server.runtime.load(
                        bf16=body.get("bf16", True),
                        cpu_offload=body.get("cpu_offload", True),
                    ),
                )
                return
            if method == "POST" and self.path == "/generate":
                self._json(200, self.server.runtime.generate(self._body()))
                return
            if method == "POST" and self.path == "/unload":
                self._body()
                self._json(200, self.server.runtime.unload())
                return
            if method == "POST" and self.path == "/shutdown":
                self._body()
                state = self.server.runtime.unload()
                self._json(202, {"accepted": True, **state})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self._json(404, {"error": "not-found"})
        except (FileNotFoundError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            self._json(409, {"error": type(exc).__name__, "detail": str(exc)})
        except Exception as exc:
            self._json(500, {"error": type(exc).__name__, "detail": str(exc)})
        finally:
            if effect:
                self.server.effect_lock.release()

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--model-path", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    args = parser.parse_args()
    if args.host != "127.0.0.1":
        raise RuntimeError("MiniMax worker is private loopback only")
    if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
        raise RuntimeError("MiniMax worker refuses venv execution")
    token = os.environ.get("AR_OMNI_WORKER_TOKEN", "")
    if len(token) < 32:
        raise RuntimeError("MiniMax worker token is missing")
    nofile = raise_nofile_limit()
    print(json.dumps({"worker_nofile": nofile}, sort_keys=True), flush=True)

    server = _Server((args.host, args.port), _Handler)
    server.runtime = MiniMaxMusic3Runtime(
        device=args.device,
        model_path=args.model_path,
        output_root=args.output_root,
    )
    server.token = token

    def _stop(_signum: int, _frame: object) -> None:
        server.runtime.request_stop()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.runtime.unload()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
