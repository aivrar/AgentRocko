"""Qualify real MiniMax generation through AR's one public ingress."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import soundfile

from agent_rocko.first_party_ui_probe import FirstPartyUiProbe
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from agent_rocko.served_ui import make_server_from_checkpoint


LEGACY_LOOPBACK_REQUEST_HEADER = "X-Agent-Rocko-Legacy-Request"


def _request(
    endpoint: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60,
) -> tuple[int, bytes, str]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request_headers = dict(headers or {})
    if method.upper() in {"POST", "PUT", "DELETE"}:
        request_headers.setdefault(LEGACY_LOOPBACK_REQUEST_HEADER, "1")
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        endpoint + path,
        data=body,
        headers=request_headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return (
                response.status,
                response.read(),
                response.headers.get("Content-Type", ""),
            )
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "")


def _json(
    endpoint: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60,
) -> tuple[int, dict[str, Any]]:
    status, body, _ = _request(
        endpoint,
        path,
        method=method,
        payload=payload,
        headers=headers,
        timeout=timeout,
    )
    value = json.loads(body.decode("utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("AR ingress returned a non-object JSON response")
    return status, value


def _port_closed(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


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
    parser.add_argument("--minimax-port", type=int, default=18291)
    args = parser.parse_args()
    if sys.prefix != sys.base_prefix:
        raise RuntimeError("public MiniMax qualification refuses a venv")
    qualification_distro = os.environ.get("WSL_DISTRO_NAME", "")
    if not qualification_distro:
        raise RuntimeError("public MiniMax qualification requires a named WSL distro")
    os.environ["AR_DISTRO_NAME"] = qualification_distro

    supervisor = AgentRockoRuntimeSupervisor(
        source_root=args.source_root,
        python_executable=sys.executable,
        state_root=args.state_root,
        cache_root=args.cache_root,
        run_root=args.run_root,
        log_root=args.log_root,
        public_port=args.ingress_port,
        tts_port=args.tts_port,
        minimax_port=args.minimax_port,
        startup_timeout=60,
    )
    ingress = None
    ingress_thread = None
    started = time.monotonic()
    load_seconds = 0.0
    generate_seconds = 0.0
    evidence: dict[str, Any] = {
        "schema_version": "1.0.0",
        "qualification": "agent-rocko-minimax-music3-public-ingress",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "venv": False,
        "public_ingress": f"127.0.0.1:{args.ingress_port}",
        "private_tts": f"127.0.0.1:{args.tts_port}",
        "private_minimax": f"127.0.0.1:{args.minimax_port}",
    }
    try:
        supervisor.start()
        ingress = make_server_from_checkpoint(
            args.checkpoint,
            host="127.0.0.1",
            port=args.ingress_port,
            shutdown_callback=supervisor.stop,
            tts_runtime=supervisor,
            omni_runtime=supervisor,
        )
        ingress_thread = threading.Thread(target=ingress.serve_forever, daemon=True)
        ingress_thread.start()
        endpoint = f"http://127.0.0.1:{args.ingress_port}"

        status_code, status = _json(endpoint, "/api/minimax_music3/status")
        if status_code != 200 or not status.get("content_installed"):
            raise RuntimeError(f"public MiniMax status failed: {status_code} {status}")

        print("Public MiniMax qualification: loading through 10190", flush=True)
        load_started = time.monotonic()
        load_code, loaded = _json(
            endpoint,
            "/api/minimax_music3/load",
            method="POST",
            payload={
                "bf16": True,
                "cpu_offload": True,
                "cpu_memory_mb": 16 * 1024,
                "reserve_mb": 256,
            },
            timeout=1800,
        )
        load_seconds = round(time.monotonic() - load_started, 3)
        if load_code != 200 or not loaded.get("state", {}).get("model_loaded"):
            raise RuntimeError(f"public MiniMax load failed: {load_code} {loaded}")

        print("Public MiniMax qualification: generating through 10190", flush=True)
        generate_started = time.monotonic()
        generate_code, generated = _json(
            endpoint,
            "/api/minimax_music3/generate",
            method="POST",
            payload={
                "job_id": f"arp_{int(time.time())}",
                "prompt": (
                    "Warm acoustic folk, 92 BPM, intimate vocal, fingerpicked "
                    "guitar, soft piano, clean studio mix."
                ),
                "lyrics": "[Verse]\nAgent Rocko follows the morning road.",
                "duration_s": 1.0,
                "seed": 28,
            },
            timeout=7200,
        )
        generate_seconds = round(time.monotonic() - generate_started, 3)
        output_url = generated.get("output_url")
        if generate_code != 200 or not isinstance(output_url, str):
            raise RuntimeError(
                f"public MiniMax generation failed: {generate_code} {generated}"
            )
        if "output_path" in generated:
            raise RuntimeError("public MiniMax response leaked its private path")
        audio_code, audio, content_type = _request(
            endpoint, output_url, timeout=60
        )
        if audio_code != 200 or content_type != "audio/wav" or not audio.startswith(b"RIFF"):
            raise RuntimeError("public MiniMax artifact delivery failed")
        private_path = supervisor.minimax_output_path(
            str(generated["job_id"]), "01.wav"
        )
        audio_info = soundfile.info(str(private_path))

        unload_code, unloaded = _json(
            endpoint,
            "/api/minimax_music3/unload",
            method="POST",
            payload={},
            timeout=240,
        )
        if unload_code != 200 or not unloaded.get("unloaded"):
            raise RuntimeError(f"public MiniMax unload failed: {unload_code} {unloaded}")

        shutdown = FirstPartyUiProbe(endpoint).shutdown(timeout_seconds=60)
        ingress_thread.join(timeout=20)
        evidence.update(
            {
                "status": "passed",
                "initial_status": status,
                "loaded": loaded,
                "generated": generated,
                "artifact": {
                    "bytes": len(audio),
                    "format": audio_info.format,
                    "subtype": audio_info.subtype,
                    "channels": audio_info.channels,
                    "sample_rate": audio_info.samplerate,
                    "frames": audio_info.frames,
                    "duration_s": round(audio_info.duration, 3),
                },
                "unloaded": unloaded,
                "shutdown": shutdown,
                "load_seconds": load_seconds,
                "generate_seconds": generate_seconds,
                "total_seconds": round(time.monotonic() - started, 3),
            }
        )
    finally:
        if ingress is not None:
            ingress.shutdown()
            ingress.server_close()
        supervisor.stop(raise_on_survivors=False)

    survivors = list(supervisor.cleanup_owned_processes())
    ports = {
        "public_ingress_closed": _port_closed(args.ingress_port),
        "private_tts_closed": _port_closed(args.tts_port),
        "private_minimax_closed": _port_closed(args.minimax_port),
    }
    if survivors or not all(ports.values()):
        raise RuntimeError(f"AR public cleanup failed: {survivors=} {ports=}")
    evidence["worker_survivors"] = survivors
    evidence.update(ports)
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
