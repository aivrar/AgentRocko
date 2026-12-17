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


def test_tts_reconcile_preserves_live_inference_and_omni_workers(tmp_path, monkeypatch):
    import subprocess
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from agent_rocko.private_worker_lifecycle import (
        PRIVATE_WORKER_SCHEMA_VERSION,
        PrivateWorkerDefinition,
    )

    containment, lifecycle, runtime = _runtime(tmp_path, monkeypatch)

    class OkHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path in {"/v1/models", "/health"}:
                self.send_response(200)
                self.end_headers()
            else:
                self.send_error(404)

    inf_port = _port()
    omni_port = _port()
    inf_srv = None
    omni_srv = None
    sleeper1 = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
    )
    sleeper2 = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
    )
    try:
        now = max(time.time_ns(), 1)
        specs = (
            ("inference.model.test-3090", "models.inference", inf_port, "/v1/models", sleeper1),
            ("omni.ace-step.test-3060", "omni.ace_step", omni_port, "/health", sleeper2),
        )
        snaps = {}
        for wid, cap, port, target, _proc in specs:
            defn = PrivateWorkerDefinition(
                schema_version=PRIVATE_WORKER_SCHEMA_VERSION,
                worker_id=wid,
                component_id=wid,
                capability_id=cap,
                host="127.0.0.1",
                port=port,
                readiness_kind="http",
                readiness_target=target,
                warm_policy="on_demand",
                idle_timeout_seconds=None,
                supports_load=True,
                supports_unload=True,
                supports_cancel=False,
                supports_graceful_stop=False,
                supports_hard_release=True,
                supported_placement_families=("dedicated_single_device",),
                expected_output_kinds=("text",),
                declared_blockers=(),
            )
            snaps[wid] = lifecycle.reserve(
                defn,
                holder_id="test-fleet",
                operation_id=f"op-{wid}",
                command_id=f"cmd-reserve-{wid}",
                observed_at_ns=now,
            )
        inf_srv = ThreadingHTTPServer(("127.0.0.1", inf_port), OkHandler)
        omni_srv = ThreadingHTTPServer(("127.0.0.1", omni_port), OkHandler)
        threading.Thread(target=inf_srv.serve_forever, daemon=True).start()
        threading.Thread(target=omni_srv.serve_forever, daemon=True).start()
        for wid, _cap, _port_num, _target, proc in specs:
            rec = containment.register(
                component_id=wid,
                operation_id=f"op-{wid}",
                pid=proc.pid,
                process_group_id=proc.pid,
                observed_at_ns=now,
                process_owner=proc,
            )
            lifecycle.attach_process(
                wid,
                expected_generation=snaps[wid].generation,
                process=rec,
                command_id=f"cmd-attach-{wid}",
                observed_at_ns=now,
            )
            lifecycle.mark_ready(
                wid,
                expected_generation=snaps[wid].generation,
                command_id=f"cmd-ready-{wid}",
                observed_at_ns=now,
            )

        status = runtime.start()
        assert status.running and status.ready
        assert lifecycle.get("inference.model.test-3090").state == "ready"
        assert lifecycle.get("omni.ace-step.test-3060").state == "ready"
        assert sleeper1.poll() is None
        assert sleeper2.poll() is None
        runtime.stop()
    finally:
        for srv in (inf_srv, omni_srv):
            if srv is not None:
                srv.shutdown()
                srv.server_close()
        for p in (sleeper1, sleeper2):
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=5)
