from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "engines" / "omni" / "server" / "omni_worker.py"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _request(port: int, token: str | None) -> tuple[int, dict]:
    headers = {} if token is None else {"X-AR-Worker-Token": token}
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/health", headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=1) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def _port_closed(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.1)
        return probe.connect_ex(("127.0.0.1", port)) != 0


def test_transferred_omni_worker_starts_idle_authenticated_and_stops_cleanly(
    tmp_path: Path,
):
    port = _free_port()
    token = "source-qualification-token"
    environment = dict(os.environ)
    environment.pop("VIRTUAL_ENV", None)
    environment.pop("PYTHONPATH", None)
    environment.update(
        {
            "AR_OMNI_WORKER_TOKEN": token,
            "AR_STATE_ROOT": str(tmp_path / "state"),
            "AR_CACHE_ROOT": str(tmp_path / "cache"),
            "AR_RUN_ROOT": str(tmp_path / "run"),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    process = subprocess.Popen(
        [
            sys.executable,
            str(WORKER),
            "--model",
            "qwen_omni_3b",
            "--variant",
            "base",
            "--port",
            str(port),
            "--device",
            "cpu",
        ],
        cwd=WORKER.parent,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 15
        status = 0
        body: dict = {}
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(
                    f"Omni worker exited during startup with {process.returncode}"
                )
            try:
                status, body = _request(port, token)
                break
            except (OSError, TimeoutError, urllib.error.URLError):
                time.sleep(0.05)
        assert status == 200
        assert body["status"] == "idle"
        assert body["loaded"] is False
        assert body["model"] == "qwen_omni_3b"
        assert body["variant"] == "base"
        assert _request(port, None)[0] == 401
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not _port_closed(port):
        time.sleep(0.05)
    assert process.poll() is not None
    assert _port_closed(port)
