"""Exercise the transferred TTS gateway under AR's real runtime supervisor."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from agent_rocko.served_ui import make_server_from_checkpoint


def _json_request(
    endpoint: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    method: str = "GET",
) -> tuple[int, Any]:
    request = urllib.request.Request(
        endpoint + path,
        headers=headers or {},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--cache-root", required=True, type=Path)
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--log-root", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--port", type=int, default=18190)
    parser.add_argument("--ingress-port", type=int, default=10190)
    args = parser.parse_args()

    if sys.prefix != sys.base_prefix:
        raise RuntimeError("qualification must use AR's direct Python")

    supervisor = AgentRockoRuntimeSupervisor(
        source_root=args.source_root,
        python_executable=sys.executable,
        state_root=args.state_root,
        cache_root=args.cache_root,
        run_root=args.run_root,
        log_root=args.log_root,
        tts_port=args.port,
    )
    result: dict[str, Any] = {
        "schema_version": "1.0.0",
        "qualification": "agent-rocko-transferred-tts-engine",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "python_prefix": sys.prefix,
        "venv": False,
        "public_ingress": f"127.0.0.1:{args.ingress_port}",
        "private_engine_endpoint": supervisor.endpoint,
        "probes": {},
    }
    ingress = None
    ingress_thread = None
    try:
        started = supervisor.start()
        if not started.running or not started.ready:
            raise RuntimeError("TTS engine supervisor did not report ready")
        headers = dict(supervisor.proxy_headers())
        ingress = make_server_from_checkpoint(
            args.checkpoint,
            host="127.0.0.1",
            port=args.ingress_port,
            shutdown_callback=supervisor.stop,
            tts_runtime=supervisor,
        )
        ingress_thread = threading.Thread(target=ingress.serve_forever, daemon=True)
        ingress_thread.start()
        public_endpoint = f"http://127.0.0.1:{args.ingress_port}"
        probes = {
            "health": _json_request(supervisor.endpoint, "/health"),
            "live": _json_request(supervisor.endpoint, "/api/live", headers=headers),
            "models": _json_request(supervisor.endpoint, "/api/models", headers=headers),
            "devices": _json_request(supervisor.endpoint, "/api/devices", headers=headers),
            "schema": _json_request(
                supervisor.endpoint, "/api/schema/tts", headers=headers
            ),
            "about": _json_request(supervisor.endpoint, "/api/about", headers=headers),
            "donor_installer_disabled": _json_request(
                supervisor.endpoint,
                "/api/setup/install/whisper",
                headers=headers,
                method="POST",
            ),
            "public_health": _json_request(public_endpoint, "/health"),
            "public_tts_status": _json_request(
                public_endpoint, "/api/engines/tts"
            ),
            "public_models": _json_request(public_endpoint, "/api/models"),
            "public_schema": _json_request(
                public_endpoint, "/api/schema/tts"
            ),
        }
        expected_status = {
            "health": 200,
            "live": 200,
            "models": 200,
            "devices": 200,
            "schema": 200,
            "about": 200,
            "donor_installer_disabled": 409,
            "public_health": 200,
            "public_tts_status": 200,
            "public_models": 200,
            "public_schema": 200,
        }
        for name, (status, _payload) in probes.items():
            if status != expected_status[name]:
                raise RuntimeError(
                    f"TTS probe {name} returned {status}, expected {expected_status[name]}"
                )
        about = probes["about"][1]
        paths = about.get("paths", {}) if isinstance(about, dict) else {}
        serialized_paths = json.dumps(paths, sort_keys=True)
        for root in (args.state_root, args.cache_root, args.run_root):
            if str(root) not in serialized_paths:
                raise RuntimeError(f"TTS about payload omits AR-owned root {root}")
        result["probes"] = {
            name: {
                "status": status,
                "payload_type": type(payload).__name__,
            }
            for name, (status, payload) in probes.items()
        }
        result["paths"] = paths
        result["status"] = "passed"
    finally:
        if ingress is not None:
            ingress.shutdown()
            ingress.server_close()
        if ingress_thread is not None:
            ingress_thread.join(timeout=5)
        supervisor.stop()
        after = supervisor.status()
        result["shutdown"] = {
            "running": after.running,
            "ready": after.ready,
            "owned_process_survivors": list(supervisor._owned_process_ids()),
        }
        if after.running or result["shutdown"]["owned_process_survivors"]:
            raise RuntimeError("TTS engine shutdown left AR-owned processes alive")

    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
