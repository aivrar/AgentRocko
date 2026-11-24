"""Qualify AR-owned VME project persistence through the one public ingress."""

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

import agent_rocko.vme_project_store as vme_project_store_module
from agent_rocko.first_party_ui_probe import FirstPartyUiProbe
from agent_rocko.served_ui import make_server_from_checkpoint
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore


LEGACY_LOOPBACK_REQUEST_HEADER = "X-Agent-Rocko-Legacy-Request"


def _request(
    endpoint: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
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
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _json_request(
    endpoint: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    status, raw = _request(endpoint, path, method=method, payload=payload)
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise RuntimeError("VME qualification received a non-object response")
    return status, value


def _port_closed(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def _shutdown(endpoint: str) -> None:
    FirstPartyUiProbe(endpoint).shutdown()


def _start_ingress(checkpoint: Path, store: AgentRockoVmeProjectStore, port: int):
    server = make_server_from_checkpoint(
        checkpoint,
        host="127.0.0.1",
        port=port,
        shutdown_callback=lambda: {"status": "ready_to_close"},
        vme_runtime=store,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--port", type=int, default=10190)
    args = parser.parse_args()

    if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
        raise RuntimeError("VME qualification refuses a virtual environment")
    distro = os.environ.get("WSL_DISTRO_NAME", "")
    if not distro:
        raise RuntimeError("VME qualification requires the AR WSL distro")
    module_path = Path(vme_project_store_module.__file__).resolve()
    site_packages = Path("/usr/local/lib/python3.14/site-packages")
    if site_packages not in module_path.parents:
        raise RuntimeError(f"VME domain is not directly installed in AR Python: {module_path}")
    if not _port_closed(args.port):
        raise RuntimeError("public ingress port was already occupied")

    store = AgentRockoVmeProjectStore(args.state_root)
    endpoint = f"http://127.0.0.1:{args.port}"
    server = None
    thread = None
    started = time.monotonic()
    evidence: dict[str, Any] = {
        "schema_version": "1.0.0",
        "qualification": "agent-rocko-vme-project-public-ingress",
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "module_path": str(module_path),
        "venv": False,
        "wsl_distro": distro,
        "public_ingress": f"127.0.0.1:{args.port}",
        "donor_runtime_used": False,
        "donor_port_used": False,
    }
    try:
        server, thread = _start_ingress(args.checkpoint, store, args.port)
        code, schema = _json_request(endpoint, "/api/project/schema")
        if code != 200 or schema.get("schema") != "vme.project":
            raise RuntimeError("VME project schema was unavailable through ingress")
        if schema.get("full_timeline_semantics_qualified") is not True:
            raise RuntimeError("typed timeline semantics were not qualified")
        if schema.get("artifact_identity_required") is not True:
            raise RuntimeError("VME project schema did not require artifact identity")

        code, current = _json_request(endpoint, "/api/project/current")
        if code != 200:
            raise RuntimeError("current VME project was unavailable")
        project = dict(current["project"])
        project["qualification_marker"] = "direct-cpython-314-public-ingress"
        project["timeline"] = dict(project["timeline"])
        project["timeline"]["clips"] = [
            {
                "id": "title-001",
                "type": "text",
                "text": "Agent Rocko",
                "in_time": 0,
                "out_time": 2,
                "timeline_start": 0,
                "track": 2,
            }
        ]
        code, saved_current = _json_request(
            endpoint,
            "/api/project/current",
            method="POST",
            payload={
                "project": project,
                "expected_change_token": current["change_token"],
            },
        )
        if code != 200 or saved_current["project"].get("qualification_marker") is None:
            raise RuntimeError("current VME project save failed")

        code, named = _json_request(
            endpoint,
            "/api/project/save",
            method="POST",
            payload={
                "name": "Linux Qualification",
                "expected_revision": 0,
                "project": project,
            },
        )
        if code != 200 or named.get("revision") != 1:
            raise RuntimeError("named VME project save failed")
        if "path" in named:
            raise RuntimeError("VME response exposed a private path")

        conflict_code, conflict = _json_request(
            endpoint,
            "/api/project/save",
            method="POST",
            payload={
                "name": "Linux Qualification",
                "expected_revision": 0,
                "project": project,
            },
        )
        if conflict_code != 409 or conflict.get("current_revision") != 1:
            raise RuntimeError("VME revision conflict did not fail closed")

        code, listing = _json_request(endpoint, "/api/project/files")
        if code != 200 or len(listing.get("projects", [])) != 2:
            raise RuntimeError("VME project listing failed")
        encoded_public = json.dumps(
            {"current": saved_current, "named": named, "listing": listing}
        )
        if str(args.state_root) in encoded_public or "/var/lib/" in encoded_public:
            raise RuntimeError("VME project API leaked its private managed root")

        _shutdown(endpoint)
        thread.join(timeout=3)
        server.server_close()
        server = None
        thread = None
        if not _port_closed(args.port):
            raise RuntimeError("VME qualification ingress survived shutdown")

        server, thread = _start_ingress(args.checkpoint, store, args.port)
        code, loaded = _json_request(
            endpoint,
            "/api/project/load",
            method="POST",
            payload={"name": "Linux Qualification"},
        )
        if code != 200 or loaded.get("revision") != 1:
            raise RuntimeError("named VME project did not survive ingress restart")
        if loaded["project"].get("qualification_marker") != project["qualification_marker"]:
            raise RuntimeError("restarted VME project content changed")

        delete_code, deleted = _json_request(
            endpoint,
            "/api/project/delete",
            method="POST",
            payload={
                "name": "Linux Qualification",
                "expected_revision": 1,
                "confirm": True,
            },
        )
        if delete_code != 200 or not deleted.get("deleted"):
            raise RuntimeError("guarded VME project cleanup failed")
        evidence.update(
            {
                "schema": schema["schema"],
                "project_version": schema["version"],
                "render_contract": schema["render_contract"],
                "current_change_token_algorithm": ":".join(
                    str(saved_current["change_token"]).split(":")[:2]
                ),
                "named_revision": 1,
                "revision_conflict_status": conflict_code,
                "restart_persistence": True,
                "guarded_delete": True,
                "private_paths_exposed": False,
                "full_timeline_semantics_qualified": False,
            }
        )
        _shutdown(endpoint)
        thread.join(timeout=3)
        server.server_close()
        server = None
        thread = None
        if not _port_closed(args.port):
            raise RuntimeError("VME ingress survived final UI shutdown")
        evidence["port_closed_after_shutdown"] = True
        evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
        evidence["status"] = "passed"
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=3)

    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
