from __future__ import annotations

import socket
import sys
import textwrap

import pytest

import agent_rocko.runtime_supervisor as runtime_module
from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.private_worker_lifecycle import PrivateWorkerLifecycleAuthority
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _source(tmp_path):
    server_root = tmp_path / "source" / "engines" / "tts_server" / "server"
    server_root.mkdir(parents=True)
    (server_root / "tts_worker.py").write_text("# worker fixture\n", encoding="utf-8")
    (server_root / "tts_api_server.py").write_text(
        textwrap.dedent(
            """
            import argparse
            import os
            import pathlib
            import threading
            from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

            parser = argparse.ArgumentParser()
            parser.add_argument("--host", required=True)
            parser.add_argument("--port", required=True, type=int)
            args = parser.parse_args()
            token_path = pathlib.Path(os.environ["AR_RUN_ROOT"]) / "engines" / "tts" / "api_token"
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text("fixture-token", encoding="utf-8")

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *_args):
                    pass

                def do_GET(self):
                    if self.path != "/health":
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.end_headers()

                def do_POST(self):
                    if self.path != "/api/shutdown":
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.end_headers()
                    threading.Thread(target=self.server.shutdown, daemon=True).start()

            server = ThreadingHTTPServer((args.host, args.port), Handler)
            server.serve_forever()
            server.server_close()
            """
        ),
        encoding="utf-8",
    )
    return tmp_path / "source"


def _runtime(tmp_path, monkeypatch):
    containment = DistroProcessContainment(
        tmp_path / "state" / "containment.sqlite3",
        distro_instance_id="distro-runtime-lifecycle-test",
    )
    lifecycle = PrivateWorkerLifecycleAuthority(
        tmp_path / "state" / "private-workers.sqlite3",
        containment=containment,
        build_id="build-test",
        instance_id="distro-runtime-lifecycle-test",
    )
    ports: list[int] = []
    while len(ports) < 3:
        candidate = _port()
        if candidate not in ports:
            ports.append(candidate)
    runtime = AgentRockoRuntimeSupervisor(
        source_root=_source(tmp_path),
        python_executable=sys.executable,
        state_root=tmp_path / "state",
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        public_port=ports[0],
        tts_port=ports[1],
        minimax_port=ports[2],
        startup_timeout=10,
        containment=containment,
        worker_lifecycle=lifecycle,
    )
    monkeypatch.setattr(runtime, "_validate_runtime", lambda: None)
    return containment, lifecycle, runtime


def test_tts_supervisor_commits_ready_listener_and_proves_exact_stop(
    tmp_path, monkeypatch
):
    containment, lifecycle, runtime = _runtime(tmp_path, monkeypatch)
    status = runtime.start()
    assert status.running and status.ready
    assert runtime._engine_log.running, "the engine log stays bounded while it runs"
    worker = lifecycle.get("tts-gateway")
    assert worker.state == "ready"
    assert worker.process.pid == status.pid
    assert len(lifecycle.discover(observed_at_ns=worker.updated_at_ns)) == 1

    runtime.stop()
    assert not runtime._engine_log.running
    assert lifecycle.get("tts-gateway").state == "stopped"
    assert lifecycle.discover(observed_at_ns=worker.updated_at_ns) == ()
    assert containment.active(component_id="tts-engine") == ()
    assert lifecycle.integrity_check()["status"] == "ok"


def test_tts_spawn_failure_releases_preallocated_listener(tmp_path, monkeypatch):
    containment, lifecycle, runtime = _runtime(tmp_path, monkeypatch)

    def fail_spawn(*_args, **_kwargs):
        raise OSError("fixture spawn refusal")

    monkeypatch.setattr(runtime_module.subprocess, "Popen", fail_spawn)
    with pytest.raises(OSError, match="fixture spawn refusal"):
        runtime.start()
    worker = lifecycle.get("tts-gateway")
    assert worker.state == "stopped"
    assert worker.cleanup_verified
    assert lifecycle.discover(observed_at_ns=worker.updated_at_ns) == ()
    assert containment.active(component_id="tts-engine") == ()
