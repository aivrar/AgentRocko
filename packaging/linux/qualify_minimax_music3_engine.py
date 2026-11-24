"""Run a real MiniMax Music 3 load/generate/unload/cleanup qualification."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import psutil
import soundfile

from agent_rocko.gpu_inventory import observe_cuda_devices
from agent_rocko.omni_placement import analyze_omni_placement
from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor


def _port_closed(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--model-path", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--cache-root", required=True, type=Path)
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--log-root", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--port", type=int, default=18291)
    args = parser.parse_args()
    if sys.prefix != sys.base_prefix:
        raise RuntimeError("MiniMax Music 3 qualification refuses a venv")

    devices_before = observe_cuda_devices()
    if not devices_before:
        raise RuntimeError("MiniMax Music 3 qualification requires CUDA")
    primary = max(devices_before, key=lambda item: int(item["vram_free_mb"]))
    available_memory_mb = psutil.virtual_memory().available // (1024 * 1024)
    placement = analyze_omni_placement(
        model="minimax_music3",
        variant="official-diffusers",
        placement_family="dedicated_single_device",
        estimated_vram_mb=22 * 1024,
        legacy_device=None,
        placement={
            "mode": "single",
            "primary_device": primary["uuid"],
            "eligible_devices": [primary["uuid"]],
            "reserve_mb": 256,
            "allow_cpu": True,
            "cpu_memory_mb": 16 * 1024,
        },
        devices=devices_before,
        managed_pids={os.getpid()},
        available_worker_memory_mb=available_memory_mb,
    )
    if not placement["valid"]:
        raise RuntimeError(f"MiniMax placement was rejected: {placement}")

    supervisor = MiniMaxMusic3Supervisor(
        source_root=args.source_root,
        placement_plan=placement,
        python_executable=sys.executable,
        model_path=args.model_path,
        state_root=args.state_root,
        cache_root=args.cache_root,
        run_root=args.run_root,
        log_root=args.log_root,
        port=args.port,
    )
    started = time.monotonic()
    worker_health: dict[str, Any] | None = None
    loaded: dict[str, Any] | None = None
    generated: dict[str, Any] | None = None
    unloaded: dict[str, Any] | None = None
    artifact: dict[str, Any] | None = None
    print("MiniMax qualification: starting dedicated worker", flush=True)
    try:
        worker_health = supervisor.start()
        if worker_health.get("venv"):
            raise RuntimeError("MiniMax worker entered a venv")
        if worker_health.get("cuda", {}).get("uuid") != placement["gpu_uuids"][0]:
            raise RuntimeError("MiniMax worker did not receive the planned stable GPU")

        load_started = time.monotonic()
        print("MiniMax qualification: loading pinned model", flush=True)
        loaded = supervisor.load(bf16=True, cpu_offload=True)
        load_seconds = round(time.monotonic() - load_started, 3)
        if not loaded.get("model_loaded"):
            raise RuntimeError("MiniMax worker did not report a loaded model")

        job_id = f"arq_{uuid.uuid4().hex[:20]}"
        generate_started = time.monotonic()
        print("MiniMax qualification: generating bounded audio", flush=True)
        generated = supervisor.generate(
            {
                "job_id": job_id,
                "prompt": (
                    "Warm acoustic folk, 92 BPM, intimate vocal, fingerpicked "
                    "guitar, soft piano, clean studio mix."
                ),
                "lyrics": "[Verse]\nMorning light wakes the quiet road.",
                "duration_s": 1.0,
                "seed": 27,
            }
        )
        generate_seconds = round(time.monotonic() - generate_started, 3)
        output_path = Path(str(generated.get("output_path") or ""))
        if not output_path.is_file():
            raise RuntimeError("MiniMax worker did not create its managed WAV")
        info = soundfile.info(str(output_path))
        if info.frames <= 0 or info.channels not in (1, 2):
            raise RuntimeError("MiniMax output WAV is invalid")
        artifact = {
            "path": str(output_path),
            "bytes": output_path.stat().st_size,
            "frames": info.frames,
            "channels": info.channels,
            "sample_rate": info.samplerate,
            "duration_s": round(info.duration, 3),
            "format": info.format,
            "subtype": info.subtype,
        }

        print("MiniMax qualification: unloading model", flush=True)
        unloaded = supervisor.unload()
        if unloaded.get("model_loaded"):
            raise RuntimeError("MiniMax worker retained the model after unload")
    finally:
        print("MiniMax qualification: stopping worker", flush=True)
        supervisor.stop(raise_on_survivors=False)

    survivors = list(supervisor.cleanup_owned_processes())
    if survivors or not _port_closed(args.port):
        raise RuntimeError(
            f"MiniMax cleanup failed: survivors={survivors}, port={args.port}"
        )
    devices_after = observe_cuda_devices()
    evidence = {
        "schema_version": "1.0.0",
        "qualification": "agent-rocko-minimax-music3-real-generation",
        "status": "passed",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "venv": False,
        "public_ingress_untouched": "127.0.0.1:10190",
        "private_worker": f"127.0.0.1:{args.port}",
        "placement": placement,
        "worker_health": worker_health,
        "loaded": loaded,
        "generated": generated,
        "unloaded": unloaded,
        "artifact": artifact,
        "load_seconds": load_seconds,
        "generate_seconds": generate_seconds,
        "total_seconds": round(time.monotonic() - started, 3),
        "devices_before": devices_before,
        "devices_after": devices_after,
        "worker_survivors": survivors,
        "private_port_closed": True,
        "license": "MiniMax-Music3 Community License",
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
