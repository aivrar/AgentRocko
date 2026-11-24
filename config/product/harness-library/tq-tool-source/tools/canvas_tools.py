"""Safe handoff tools for opening live local applications in TQ Canvas."""

from __future__ import annotations

import ipaddress
import json
import os
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from agent.agent_tools import register_tool
from tools.builtin import _validate_agent_read_path


_WINDOWS_CURL = Path("/mnt/c/Windows/System32/curl.exe")


@register_tool(
    "canvas_open_artifact",
    "Open one existing workspace file in the user's live TQ Canvas. Use this "
    "read-only publication gateway when the user asks to show or display an "
    "existing file. Do not use a typed artifact compiler for this job. A "
    "successful result emits a validated canvas_path.",
    category="apps",
    parallel_safe=True,
)
def canvas_open_artifact(path: str, label: str = "") -> str:
    """Validate and publish one existing workspace file to TQ Canvas."""
    validated = _validate_agent_read_path(path)
    if validated is None:
        return json.dumps({
            "ok": False,
            "error": "The Canvas artifact path is outside the allowed workspace",
        })
    if not os.path.isfile(validated):
        return json.dumps({
            "ok": False,
            "error": "The Canvas artifact path is not an existing file",
        })
    return json.dumps({
        "ok": True,
        "canvas_path": validated,
        "label": str(label or Path(validated).name).strip()[:160],
        "read_only": True,
    })


def _normalize_loopback_url(value: str) -> tuple[str, str, int]:
    raw = str(value or "").strip()
    if not raw or len(raw) > 2048:
        raise ValueError("A local application URL is required (maximum 2048 characters)")
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid local application URL: {exc}") from exc
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Canvas local applications require an http:// or https:// URL")
    if parsed.username or parsed.password:
        raise ValueError("Credentials are not allowed in a Canvas local application URL")
    host = str(parsed.hostname or "").lower()
    if host == "localhost":
        pass
    else:
        try:
            if not ipaddress.ip_address(host).is_loopback:
                raise ValueError("Canvas live applications are restricted to loopback hosts")
        except ValueError as exc:
            if "restricted to loopback" in str(exc):
                raise
            raise ValueError(
                "Canvas live applications are restricted to localhost or a loopback IP"
            ) from exc
    port = port or (443 if parsed.scheme == "https" else 80)
    normalized = urlunsplit((
        parsed.scheme,
        parsed.netloc,
        parsed.path or "/",
        parsed.query,
        parsed.fragment,
    ))
    return normalized, host, port


@register_tool(
    "canvas_open_local_url",
    "Open an already-running local web application in the user's live TQ Canvas. "
    "The URL must use localhost or a loopback IP. Start the application first, "
    "then call this tool; a successful result emits canvas_url for the served UI.",
    category="general",
)
def canvas_open_local_url(
    url: str,
    label: str = "Local application",
    require_ready: bool = True,
    timeout_seconds: float = 3.0,
) -> str:
    """Validate and publish a live loopback URL for TQ Canvas.

    Args:
        url: Running local HTTP(S) application URL.
        label: Short user-facing description of the application.
        require_ready: Require the URL's loopback port to accept a connection.
        timeout_seconds: Bounded readiness probe timeout, from 0.2 to 5 seconds.
    """
    try:
        normalized, host, port = _normalize_loopback_url(url)
    except ValueError as exc:
        return json.dumps({"ok": False, "error": str(exc)})

    if require_ready:
        timeout = max(0.2, min(float(timeout_seconds), 5.0))
        socket_error = ""
        try:
            connection = socket.create_connection((host, port), timeout=timeout)
            connection.close()
        except OSError as exc:
            socket_error = str(exc)
            # Portable TQ runs in WSL, while a project may use the owned
            # Windows Node runtime. A Windows-bound loopback listener is not
            # reachable from WSL's own localhost, so probe it through the
            # system curl executable without a shell or redirect following.
            ready_on_windows = False
            if _WINDOWS_CURL.is_file():
                try:
                    probe = subprocess.run(
                        [
                            str(_WINDOWS_CURL),
                            "--silent",
                            "--show-error",
                            "--head",
                            "--max-time",
                            str(timeout),
                            "--output",
                            "NUL",
                            "--write-out",
                            "%{http_code}",
                            normalized,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=timeout + 1.0,
                        check=False,
                    )
                    ready_on_windows = (
                        probe.returncode == 0
                        and probe.stdout.strip() not in {"", "000"}
                    )
                except (OSError, subprocess.SubprocessError):
                    ready_on_windows = False
            if not ready_on_windows:
                return json.dumps({
                    "ok": False,
                    "error": f"Local application is not accepting connections on {host}:{port}",
                    "detail": socket_error,
                })

    return json.dumps({
        "ok": True,
        "canvas_url": normalized,
        "label": str(label or "Local application").strip()[:160],
        "host": host,
        "port": port,
        "live": True,
    })
