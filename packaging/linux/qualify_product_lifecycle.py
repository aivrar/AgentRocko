"""Prove the installed AR CLI, unified ingress, UI shutdown, and cleanup path."""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from agent_rocko.first_party_ui_probe import FirstPartyUiProbe
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor


def _get(url: str) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.status, response.read()


def _listener_accepts(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--cache-root", required=True, type=Path)
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--log-root", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--ingress-port", type=int, default=10190)
    parser.add_argument("--tts-port", type=int, default=18190)
    args = parser.parse_args()

    if sys.prefix != sys.base_prefix:
        raise RuntimeError("product lifecycle qualification refuses a venv")
    args.log_root.mkdir(parents=True, exist_ok=True)
    product_log = args.log_root / "qualified-product.log"
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("VIRTUAL_ENV", None)
    environment.update(
        {
            "AR_ENABLE_EMBEDDED_ENGINES": "1",
            "AR_INSTALLED_SOURCE": str(args.source_root),
            "AR_PYTHON": sys.executable,
            "AR_STATE_ROOT": str(args.state_root),
            "AR_CACHE_ROOT": str(args.cache_root),
            "AR_RUN_ROOT": str(args.run_root),
            "AR_LOG_ROOT": str(args.log_root),
            "AR_PORT": str(args.ingress_port),
            "AR_TTS_INTERNAL_PORT": str(args.tts_port),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    command = [
        sys.executable,
        "-m",
        "agent_rocko.cli",
        "serve",
        "--checkpoint",
        str(args.checkpoint),
        "--host",
        "127.0.0.1",
        "--port",
        str(args.ingress_port),
    ]
    process = None
    probes: dict[str, int | bool] = {}
    with product_log.open("w", encoding="utf-8") as log_stream:
        try:
            process = subprocess.Popen(
                command,
                cwd="/",
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log_stream,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
            endpoint = f"http://127.0.0.1:{args.ingress_port}"
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(
                        f"AR product exited during startup with {process.returncode}; "
                        f"see {product_log}"
                    )
                try:
                    probes["health"], _ = _get(endpoint + "/health")
                    probes["models"], _ = _get(endpoint + "/api/models")
                    probes["page"], _ = _get(endpoint + "/")
                    break
                except (OSError, urllib.error.URLError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("AR unified ingress did not become ready")

            shutdown_payload = FirstPartyUiProbe(endpoint).shutdown(
                timeout_seconds=30
            )
            probes["shutdown"] = 200
            process.wait(timeout=30)
            if process.returncode != 0:
                raise RuntimeError(f"AR product shutdown returned {process.returncode}")
            if shutdown_payload.get("clean") is not True and shutdown_payload.get(
                "status"
            ) not in {"completed", "ready_to_close"}:
                raise RuntimeError("AR shutdown response did not confirm cleanup")
        finally:
            if process is not None and process.poll() is None:
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                    process.wait(timeout=10)
                except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                    except (OSError, ProcessLookupError):
                        pass

    supervisor = AgentRockoRuntimeSupervisor(
        source_root=args.source_root,
        python_executable=sys.executable,
        state_root=args.state_root,
        cache_root=args.cache_root,
        run_root=args.run_root,
        log_root=args.log_root,
        public_port=args.ingress_port,
        tts_port=args.tts_port,
    )
    survivors = supervisor._owned_process_ids()
    ingress_open = _listener_accepts(args.ingress_port)
    tts_open = _listener_accepts(args.tts_port)
    if survivors or ingress_open or tts_open:
        supervisor.cleanup_owned_processes()
        raise RuntimeError(
            "full shutdown left runtime state alive: "
            f"pids={survivors}, ingress_open={ingress_open}, tts_open={tts_open}"
        )
    evidence = {
        "schema_version": "1.0.0",
        "qualification": "agent-rocko-product-lifecycle",
        "status": "passed",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "venv": False,
        "public_ingress": f"127.0.0.1:{args.ingress_port}",
        "private_tts": f"127.0.0.1:{args.tts_port}",
        "probes": probes,
        "shutdown": {
            "product_returncode": process.returncode if process else None,
            "owned_process_survivors": list(survivors),
            "public_ingress_open": ingress_open,
            "private_tts_open": tts_open,
        },
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
