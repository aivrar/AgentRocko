"""Native runtime discovery, readiness, and bind diagnostics.

This module keeps platform and network decisions out of ``bridge.py``.  It is
deliberately stdlib-only so it can run before optional portable dependencies
have been imported.
"""
from __future__ import annotations

import ipaddress
import os
import platform
import socket
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable


DISCOVERY_SCHEMA = "apphub.local-endpoint"
DISCOVERY_SCHEMA_VERSION = 2
DISCOVERY_ALIAS_COMPATIBILITY = "through-2027-07-15"
API_CONTRACT = "vme.local-api.v1"
DESKTOP_UI_CONTRACT = "vme.desktop-ui.v1"
CRITICAL_UI_MODULES = (
    "api",
    "MediaLibrary",
    "Player",
    "Project",
    "Render",
    "Timeline",
)
CRITICAL_UI_DOM = (
    "btnRender",
    "btnShutdown",
    "mediaList",
    "previewFrame",
    "sysBadge",
    "timelineTrack",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_env(name: str, default: str = "", limit: int = 512) -> str:
    value = str(os.environ.get(name, default) or "").strip()
    return value[:limit]


def _host_text(host: str) -> str:
    value = str(host or "").strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return value or "127.0.0.1"


def _is_wildcard(host: str) -> bool:
    return _host_text(host).lower() in {"0.0.0.0", "::", "*"}


def _is_loopback(host: str) -> bool:
    value = _host_text(host).lower()
    if value in {"localhost", "localhost.localdomain"}:
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def _url_host(host: str) -> str:
    value = _host_text(host)
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        return value
    return f"[{value}]" if parsed.version == 6 else value


def http_url(host: str, port: int, path: str = "") -> str:
    suffix = "/" if path == "/" else str(path or "")
    if suffix and not suffix.startswith("/"):
        suffix = "/" + suffix
    return f"http://{_url_host(host)}:{int(port)}{suffix}"


def _dedupe_hosts(hosts: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in hosts:
        host = _host_text(raw)
        try:
            parsed = ipaddress.ip_address(host)
        except ValueError:
            continue
        if parsed.is_unspecified or parsed.is_multicast:
            continue
        key = parsed.compressed.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(parsed.compressed)
    return out


def local_network_hosts() -> list[str]:
    """Return bounded local interface candidates without shelling out.

    Hostname resolution covers multiple adapters on normal Windows and Linux
    installs.  The UDP connect adds the OS-selected route address without
    sending traffic and is allowed to fail on an offline machine.
    """
    candidates: list[str] = []
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, 0, socket.SOCK_STREAM):
            address = item[4][0]
            candidates.append(address)
    except OSError:
        pass
    for family, target in (
        (socket.AF_INET, ("192.0.2.1", 9)),
        (socket.AF_INET6, ("2001:db8::1", 9, 0, 0)),
    ):
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.settimeout(0.1)
                sock.connect(target)
                candidates.append(sock.getsockname()[0])
        except OSError:
            pass
    return [host for host in _dedupe_hosts(candidates) if not _is_loopback(host)][:16]


def tcp_reachable(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((_host_text(host), int(port)), timeout=max(0.05, timeout)):
            return True
    except OSError:
        return False


def _role(host: str, port: int) -> dict[str, str]:
    return {
        "host": _host_text(host),
        "api": http_url(host, port),
        "web": http_url(host, port, "/"),
    }


def build_endpoint_publication(
    bind_host: str,
    port: int,
    *,
    is_wsl: bool,
    network_hosts: Iterable[str] | None = None,
    probe: Callable[[str, int], bool] | None = None,
    publish_lan: bool = False,
) -> dict:
    """Build schema-v2 endpoint roles from the address actually bound.

    Every published role must pass ``probe``.  The flattened ``endpoints``
    dictionary remains for older AppHub readers; schema-v2 consumers should
    use ``endpoint_roles``.
    """
    bound = _host_text(bind_host)
    actual_port = int(port)
    reachable = probe or (lambda host, value: tcp_reachable(host, value))
    exact_network = not _is_wildcard(bound) and not _is_loopback(bound)
    need_network_roles = exact_network or is_wsl or publish_lan
    if network_hosts is None:
        supplied_networks = _dedupe_hosts(
            local_network_hosts() if need_network_roles else []
        )
    else:
        supplied_networks = _dedupe_hosts(network_hosts)
    roles: dict[str, object] = {}

    loopback_candidates = ["::1", "127.0.0.1"] if ":" in bound else ["127.0.0.1", "::1"]
    if _is_loopback(bound):
        loopback_candidates.insert(0, bound)
    if _is_wildcard(bound) or _is_loopback(bound):
        for candidate in _dedupe_hosts(loopback_candidates):
            if reachable(candidate, actual_port):
                roles["loopback"] = _role(candidate, actual_port)
                break

    # A native loopback-only launch has no LAN/WSL role to publish. Probing
    # every inactive adapter here used to add up to four seconds after the
    # authenticated readiness milestone, delaying discovery publication for
    # endpoints the caller had explicitly not requested.
    network_candidates = (
        [bound] if exact_network else supplied_networks
    ) if need_network_roles else []
    reachable_networks = [
        _role(candidate, actual_port)
        for candidate in network_candidates
        if reachable(candidate, actual_port)
    ]
    if is_wsl and reachable_networks:
        roles["wsl"] = reachable_networks[0]
    if (publish_lan or exact_network) and reachable_networks:
        roles["lan"] = reachable_networks

    if exact_network:
        primary_role = "wsl" if is_wsl and "wsl" in roles else "lan"
    elif is_wsl and _is_wildcard(bound) and "wsl" in roles:
        primary_role = "wsl"
    else:
        primary_role = "loopback"

    primary: dict[str, str] | None = None
    selected = roles.get(primary_role)
    if isinstance(selected, list):
        primary = selected[0] if selected else None
    elif isinstance(selected, dict):
        primary = selected
    if primary is None:
        for value in roles.values():
            if isinstance(value, list) and value:
                primary = value[0]
                break
            if isinstance(value, dict):
                primary = value
                break
    if primary is None:
        raise RuntimeError(
            f"bound endpoint {bound}:{actual_port} did not pass local reachability validation"
        )

    endpoints = {"api": primary["api"], "web": primary["web"]}
    aliases: dict[str, str] = {}
    loopback = roles.get("loopback")
    if isinstance(loopback, dict):
        endpoints.update({
            "loopback_api": loopback["api"],
            "loopback_web": loopback["web"],
            "localhost_api": loopback["api"],
            "localhost_web": loopback["web"],
        })
        aliases.update({
            "localhost_api": "loopback.api",
            "localhost_web": "loopback.web",
        })
    wsl = roles.get("wsl")
    if isinstance(wsl, dict):
        endpoints.update({"wsl_api": wsl["api"], "wsl_web": wsl["web"]})
    lan = roles.get("lan")
    if isinstance(lan, list) and lan:
        endpoints.update({"lan_api": lan[0]["api"], "lan_web": lan[0]["web"]})

    return {
        "endpoints": endpoints,
        "endpoint_roles": {
            "version": 2,
            "primary_role": primary_role,
            "primary": dict(primary),
            "roles": roles,
            "aliases": aliases,
            "alias_compatibility": DISCOVERY_ALIAS_COMPATIBILITY,
            "bind": {"host": bound, "port": actual_port},
        },
    }


def runtime_identity(*, app_dir: str | Path, data_dir: str | Path) -> dict:
    runtime_id = _safe_env("VME_RUNTIME_ID") or uuid.uuid4().hex
    return {
        "runtime_id": runtime_id,
        "build_id": _safe_env("VME_BUILD_ID", "development"),
        "payload_id": _safe_env("VME_PAYLOAD_ID", "development"),
        "api_contract": API_CONTRACT,
        "ui_contract": DESKTOP_UI_CONTRACT,
        "platform": sys.platform,
        "os_name": os.name,
        "platform_release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "python_executable": str(Path(sys.executable).resolve()),
        "app_dir": str(Path(app_dir).resolve()),
        "data_dir": str(Path(data_dir).resolve()),
        "launcher_pid": _safe_env("VME_LAUNCHER_PID"),
        "portable": bool(_safe_env("VME_PORTABLE_ROOT")),
    }


def validate_ui_readiness(payload: object, identity: dict) -> dict:
    """Validate the browser's app-defined readiness claim.

    Navigation success is deliberately insufficient: the page must prove that
    it loaded the index for this backend runtime, the expected UI/API contract,
    and every editor-critical module/DOM anchor. Returned diagnostics contain
    bounded identifiers only, never project content or the session credential.
    """

    if not isinstance(payload, dict):
        return {"ok": False, "errors": ["payload_not_object"]}

    errors: list[str] = []
    expected = {
        "schema": "vme.ui-ready.v1",
        "runtime_id": str(identity.get("runtime_id") or ""),
        "build_id": str(identity.get("build_id") or ""),
        "payload_id": str(identity.get("payload_id") or ""),
        "api_contract": API_CONTRACT,
        "ui_contract": DESKTOP_UI_CONTRACT,
    }
    for name, value in expected.items():
        if str(payload.get(name) or "") != value:
            errors.append(f"{name}_mismatch")

    modules = payload.get("critical_modules")
    if not isinstance(modules, list) or {
        str(item) for item in modules if isinstance(item, str)
    } != set(CRITICAL_UI_MODULES):
        errors.append("critical_modules_mismatch")

    dom = payload.get("critical_dom")
    if not isinstance(dom, list) or {
        str(item) for item in dom if isinstance(item, str)
    } != set(CRITICAL_UI_DOM):
        errors.append("critical_dom_mismatch")

    return {
        "ok": not errors,
        "errors": errors[:16],
        "schema": expected["schema"],
        "api_contract": API_CONTRACT,
        "ui_contract": DESKTOP_UI_CONTRACT,
        "critical_modules": list(CRITICAL_UI_MODULES),
        "critical_dom": list(CRITICAL_UI_DOM),
    }


class StartupHealth:
    """Thread-safe startup milestones with immutable runtime identities."""

    _ORDER = (
        "process_started",
        "port_bound",
        "authenticated_health_ready",
        "app_index_ready",
        "ui_ready",
    )

    def __init__(self, identity: dict):
        self._lock = threading.RLock()
        self._identity = dict(identity)
        self._started = time.monotonic()
        now = _utc_now()
        self._milestones = {
            name: {"ready": name == "process_started", "at": now if name == "process_started" else ""}
            for name in self._ORDER
        }
        self._details: dict[str, object] = {}

    def mark(self, name: str, ready: bool = True, **details: object) -> None:
        if name not in self._milestones:
            raise KeyError(name)
        with self._lock:
            state = self._milestones[name]
            state["ready"] = bool(ready)
            state["at"] = _utc_now() if ready else ""
            if details:
                self._details[name] = dict(details)

    def snapshot(self) -> dict:
        with self._lock:
            milestones = {name: dict(value) for name, value in self._milestones.items()}
            details = dict(self._details)
        ready_through = "not_started"
        for name in self._ORDER:
            if not milestones[name]["ready"]:
                break
            ready_through = name
        return {
            "schema": "vme.startup-health",
            "version": 1,
            "ready": bool(milestones["authenticated_health_ready"]["ready"]),
            "ui_ready": bool(milestones["ui_ready"]["ready"]),
            "ready_through": ready_through,
            "uptime_seconds": round(max(0.0, time.monotonic() - self._started), 3),
            "milestones": milestones,
            "details": details,
            "identity": dict(self._identity),
        }


def _netstat_owner_windows(port: int, timeout: float) -> list[dict]:
    executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "netstat.exe"
    if not executable.is_file():
        return []
    try:
        result = subprocess.run(
            [str(executable), "-ano", "-p", "TCP"],
            capture_output=True,
            text=True,
            timeout=max(0.2, timeout),
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    owners: list[dict] = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP" or parts[3].upper() != "LISTENING":
            continue
        local = parts[1]
        if not local.rsplit(":", 1)[-1].isdigit() or int(local.rsplit(":", 1)[-1]) != int(port):
            continue
        try:
            pid = int(parts[-1])
        except ValueError:
            continue
        owners.append({"pid": pid, "local": local, "process": _windows_process_name(pid)})
    return owners[:8]


def _windows_process_name(pid: int) -> str:
    """Return a bounded executable name for a PID without optional packages."""

    try:
        import ctypes
        from ctypes import wintypes

        query_limited_information = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(query_limited_information, False, int(pid))
        if not handle:
            return ""
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            length = wintypes.DWORD(len(buffer))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
                return Path(buffer.value).name[:160]
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    return ""


def _proc_owner_linux(port: int) -> list[dict]:
    """Read listening socket inodes and owning PIDs from procfs, bounded."""
    inodes: set[str] = set()
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(name).read_text(encoding="ascii", errors="replace").splitlines()[1:]
        except OSError:
            continue
        for line in lines[:65536]:
            fields = line.split()
            if len(fields) < 10 or fields[3] != "0A":
                continue
            try:
                local_port = int(fields[1].rsplit(":", 1)[-1], 16)
            except ValueError:
                continue
            if local_port == int(port):
                inodes.add(fields[9])
    if not inodes:
        return []
    owners: list[dict] = []
    try:
        pids = [entry for entry in Path("/proc").iterdir() if entry.name.isdigit()][:32768]
    except OSError:
        return []
    for proc in pids:
        fd_dir = proc / "fd"
        try:
            fds = list(fd_dir.iterdir())[:4096]
        except OSError:
            continue
        matched = False
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:[") and target[8:-1] in inodes:
                matched = True
                break
        if not matched:
            continue
        process = ""
        try:
            process = (proc / "comm").read_text(encoding="utf-8", errors="replace").strip()[:120]
        except OSError:
            pass
        owners.append({"pid": int(proc.name), "local": f"*:{port}", "process": process})
        if len(owners) >= 8:
            break
    return owners


def port_diagnostics(
    host: str,
    port: int,
    *,
    is_wsl: bool | None = None,
    log_path: str | Path | None = None,
) -> dict:
    wsl = bool(is_wsl) if is_wsl is not None else (
        sys.platform.startswith("linux") and "microsoft" in platform.release().lower()
    )
    owners = _netstat_owner_windows(port, 2.0) if os.name == "nt" else _proc_owner_linux(port)
    runtime = "windows" if os.name == "nt" else ("wsl" if wsl else "linux")
    active_log = str(Path(log_path).resolve()) if log_path else ""
    if runtime == "windows":
        guidance = (
            "Close the listed owning application or relaunch Video Maker Editor with "
            "--port <free-port>. No process was terminated automatically."
        )
    else:
        guidance = (
            "Inspect the listed PID with ps, close that exact application, or set "
            "BRIDGE_PORT to a free port. Do not use a broad pkill command."
        )
    return {
        "runtime": runtime,
        "bind": {"host": _host_text(host), "port": int(port)},
        "owners": owners,
        "log": active_log,
        "guidance": guidance,
        "automatic_kill": False,
    }


__all__ = [
    "API_CONTRACT",
    "CRITICAL_UI_DOM",
    "CRITICAL_UI_MODULES",
    "DESKTOP_UI_CONTRACT",
    "DISCOVERY_ALIAS_COMPATIBILITY",
    "DISCOVERY_SCHEMA",
    "DISCOVERY_SCHEMA_VERSION",
    "StartupHealth",
    "build_endpoint_publication",
    "http_url",
    "local_network_hosts",
    "port_diagnostics",
    "runtime_identity",
    "tcp_reachable",
    "validate_ui_readiness",
]
