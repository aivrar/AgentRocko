"""Run a real SpeechT5 worker, synthesis, artifact, unload, and cleanup proof."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from agent_rocko.served_ui import make_server_from_checkpoint


LEGACY_LOOPBACK_REQUEST_HEADER = "X-Agent-Rocko-Legacy-Request"


def _request(
    endpoint: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 180,
) -> tuple[int, bytes, str]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if method.upper() in {"POST", "PUT", "DELETE"}:
        headers[LEGACY_LOOPBACK_REQUEST_HEADER] = "1"
    request = urllib.request.Request(
        endpoint + path, data=body, headers=headers, method=method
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
    timeout: float = 180,
) -> tuple[int, Any]:
    status, body, _ = _request(
        endpoint, path, method=method, payload=payload, timeout=timeout
    )
    return status, json.loads(body.decode("utf-8"))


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
        raise RuntimeError("SpeechT5 qualification refuses a venv")

    supervisor = AgentRockoRuntimeSupervisor(
        source_root=args.source_root,
        python_executable=sys.executable,
        state_root=args.state_root,
        cache_root=args.cache_root,
        run_root=args.run_root,
        log_root=args.log_root,
        public_port=args.ingress_port,
        tts_port=args.tts_port,
        startup_timeout=60,
    )
    ingress = None
    ingress_thread = None
    evidence: dict[str, Any] = {
        "schema_version": "1.0.0",
        "qualification": "agent-rocko-speecht5-real-synthesis",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "venv": False,
        "public_ingress": f"127.0.0.1:{args.ingress_port}",
        "private_tts": f"127.0.0.1:{args.tts_port}",
        "device": "cpu",
    }
    try:
        supervisor.start()
        ingress = make_server_from_checkpoint(
            args.checkpoint,
            host="127.0.0.1",
            port=args.ingress_port,
            shutdown_callback=supervisor.stop,
            tts_runtime=supervisor,
        )
        ingress_thread = threading.Thread(target=ingress.serve_forever, daemon=True)
        ingress_thread.start()
        endpoint = f"http://127.0.0.1:{args.ingress_port}"

        load_started = time.monotonic()
        load_status, load_payload = _json(
            endpoint,
            "/api/models/speecht5/load?device=cpu",
            method="POST",
            timeout=240,
        )
        if load_status == 202:
            ready_status, ready_payload = _json(
                endpoint,
                "/api/ready?model=speecht5&timeout=240",
                timeout=260,
            )
            if ready_status != 200 or not ready_payload.get("ready"):
                raise RuntimeError(
                    f"SpeechT5 did not become ready ({ready_status}): {ready_payload}"
                )
            load_payload = ready_payload
        elif load_status != 200:
            raise RuntimeError(f"SpeechT5 load failed ({load_status}): {load_payload}")

        synthesis_started = time.monotonic()
        synth_status, synth_payload = _json(
            endpoint,
            "/api/tts/speecht5",
            method="POST",
            payload={
                "text": "Agent Rocko unified speech synthesis is working.",
                "voice": "neutral",
                "output_format": "wav",
                "skip_post_process": True,
            },
            timeout=300,
        )
        if synth_status != 200 or synth_payload.get("status") != "completed":
            raise RuntimeError(
                f"SpeechT5 synthesis failed ({synth_status}): {synth_payload}"
            )
        job_id = synth_payload.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            raise RuntimeError("SpeechT5 synthesis omitted its job identity")

        info_status, info = _json(endpoint, f"/api/jobs/{job_id}/output/info")
        if info_status != 200 or not isinstance(info, dict):
            raise RuntimeError(f"SpeechT5 artifact metadata failed: {info_status}")
        audio_status, audio, content_type = _request(
            endpoint, f"/api/jobs/{job_id}/output", timeout=60
        )
        if audio_status != 200 or len(audio) <= 44 or not audio.startswith(b"RIFF"):
            raise RuntimeError("SpeechT5 output is not a nonempty WAV artifact")

        unload_status, unload = _json(
            endpoint, "/api/models/speecht5/unload", method="POST", timeout=60
        )
        if unload_status != 200:
            raise RuntimeError(f"SpeechT5 unload failed ({unload_status}): {unload}")
        workers_status, workers = _json(endpoint, "/api/workers")
        worker_entries = workers.get("workers") if isinstance(workers, dict) else None
        if workers_status != 200 or worker_entries != []:
            raise RuntimeError(f"SpeechT5 workers survived unload: {workers}")

        evidence.update(
            {
                "status": "passed",
                "job_id": job_id,
                "load_seconds": round(synthesis_started - load_started, 3),
                "synthesis_seconds": round(time.monotonic() - synthesis_started, 3),
                "artifact": {
                    "bytes": len(audio),
                    "content_type": content_type,
                    "duration_sec": info.get("duration_sec"),
                    "sample_rate": info.get("sample_rate"),
                    "channels": info.get("channels"),
                    "format": info.get("format"),
                },
                "unload": {"status": unload_status, "workers_remaining": 0},
            }
        )
    finally:
        if ingress is not None:
            ingress.shutdown()
            ingress.server_close()
        if ingress_thread is not None:
            ingress_thread.join(timeout=5)
        supervisor.stop()
        survivors = supervisor._owned_process_ids()
        evidence["shutdown"] = {"owned_process_survivors": list(survivors)}
        if survivors:
            raise RuntimeError(f"SpeechT5 cleanup left processes alive: {survivors}")

    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
