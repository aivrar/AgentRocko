"""Read-only system and workspace diagnostics for agent orchestration.

These tools are intentionally bounded. They give local agents enough
structured visibility to make decisions without resorting to broad shell
probes, recursive scans, or host-heavy polling loops.
"""
from __future__ import annotations

import ctypes
import csv
import fnmatch
import html
import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Iterable

from agent.agent_tools import register_tool, registry
from tools.builtin import _app_root_for_host, _posixish, _validate_agent_path


_SKIP_DIRS = {
    ".git",
    ".hg",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "node_modules",
}
_BINARY_EXTS = {
    ".bin",
    ".dll",
    ".exe",
    ".gguf",
    ".onnx",
    ".png",
    ".jpg",
    ".jpeg",
    ".safetensors",
    ".so",
    ".zip",
}
_INCOMPLETE_SUFFIXES = (
    ".aria2",
    ".crdownload",
    ".download",
    ".incomplete",
    ".lock",
    ".part",
    ".partial",
    ".tmp",
)


def _json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=True, sort_keys=True)


def _bounded_int(value, default: int, minimum: int, maximum: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(minimum, min(maximum, n))


def _resolve_path(path: str = "/opt/app") -> tuple[Path | None, str | None]:
    normalized = _validate_agent_path(path or "/opt/app")
    if not normalized:
        return None, f"path is outside the agent allowlist: {path!r}"
    return Path(normalized), None


def _safe_child(root: Path, rel: str) -> Path | None:
    if not rel:
        return None
    rel = rel.replace("\\", "/").lstrip("/")
    if "\x00" in rel:
        return None
    pure = Path(rel)
    if pure.is_absolute() or ".." in pure.parts:
        return None
    target = root / pure
    try:
        root_real = _posixish(root.resolve(strict=False))
        target_real = _posixish(target.resolve(strict=False))
    except OSError:
        return None
    if target_real == root_real or target_real.startswith(root_real.rstrip("/") + "/"):
        return target
    return None


def _is_hidden(path: Path, root: Path) -> bool:
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError:
        rel_parts = path.parts
    return any(part.startswith(".") for part in rel_parts if part not in (".", ".."))


def _iter_files(
    root: Path,
    *,
    max_files: int = 1000,
    max_depth: int = 5,
    include_hidden: bool = False,
) -> Iterable[Path]:
    root = root.resolve(strict=False)
    if not root.exists():
        return
    stack: list[tuple[Path, int]] = [(root, 0)]
    yielded = 0
    while stack and yielded < max_files:
        current, depth = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except (OSError, PermissionError):
            continue
        for entry in entries:
            if yielded >= max_files:
                break
            name = entry.name
            if not include_hidden and name.startswith("."):
                continue
            if entry.is_dir():
                if depth >= max_depth:
                    continue
                if name in _SKIP_DIRS:
                    continue
                stack.append((entry, depth + 1))
                continue
            if entry.is_file():
                yielded += 1
                yield entry


def _rel(root: Path, path: Path) -> str:
    try:
        root_real = root.resolve(strict=False)
        path_real = path.resolve(strict=False)
        return _posixish(path_real.relative_to(root_real).as_posix())
    except (ValueError, OSError):
        return _posixish(str(path))


def _read_mem_snapshot() -> dict:
    def _memory_values(total: int, available: int, used_percent) -> dict:
        total = max(0, int(total or 0))
        available = max(0, min(total, int(available or 0)))
        used = max(0, total - available)
        gib = 1024 ** 3
        return {
            "total_bytes": total,
            "available_bytes": available,
            "used_bytes": used,
            "total_gib": round(total / gib, 2),
            "available_gib": round(available / gib, 2),
            "used_gib": round(used / gib, 2),
            "used_percent": used_percent,
        }

    if os.name == "nt":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return _memory_values(
                status.ullTotalPhys,
                status.ullAvailPhys,
                int(status.dwMemoryLoad),
            )
        return {"error": "GlobalMemoryStatusEx failed"}

    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        values: dict[str, int] = {}
        for line in meminfo.read_text("utf-8", errors="ignore").splitlines():
            if ":" not in line:
                continue
            key, rest = line.split(":", 1)
            match = re.search(r"\d+", rest)
            if match:
                values[key] = int(match.group(0)) * 1024
        total = values.get("MemTotal", 0)
        available = values.get("MemAvailable", values.get("MemFree", 0))
        used_percent = int(round(((total - available) / total) * 100)) if total else None
        return _memory_values(total, available, used_percent)
    return {"error": "memory snapshot unavailable"}


def _gpu_snapshot() -> dict:
    try:
        # Reuse the bridge's guarded short-lived cache. It prevents multiple
        # simultaneous UI/agent callers from spawning competing nvidia-smi
        # probes when the driver is slow or recovering.
        from bridge_common import detect_gpus
        rows = detect_gpus(fresh=False)
    except (ImportError, OSError, RuntimeError) as exc:
        return {"available": False, "reason": str(exc)[:500]}
    gpus = [
        {
            "index": str(row.get("id", "")),
            "name": str(row.get("name", "")),
            "temperature_c": _bounded_int(row.get("temp"), -1, -1, 200),
            "memory_used_mb": _bounded_int(row.get("vram_used"), 0, 0, 10_000_000),
            "memory_total_mb": _bounded_int(row.get("vram_total"), 0, 0, 10_000_000),
        }
        for row in rows
    ]
    return {
        "available": bool(gpus),
        "gpus": gpus,
        "source": "shared_guarded_cache",
    }


@register_tool(
    "system_resource_snapshot",
    "Return a bounded JSON snapshot of CPU count, memory, app disk space, "
    "and optional GPU status. Use instead of repeated shell polling.",
    category="system",
)
def system_resource_snapshot(include_gpu: bool = True) -> str:
    disk_root = Path(_app_root_for_host())
    try:
        disk = shutil.disk_usage(disk_root)
        disk_payload = {
            "path": _posixish(str(disk_root)),
            "total_bytes": disk.total,
            "used_bytes": disk.used,
            "free_bytes": disk.free,
        }
    except OSError as exc:
        disk_payload = {"path": _posixish(str(disk_root)), "error": str(exc)}
    payload = {
        "ok": True,
        "platform": os.name,
        "pid": os.getpid(),
        "cpu_count": os.cpu_count(),
        "cwd": _posixish(os.getcwd()),
        "app_root": _posixish(str(disk_root)),
        "memory": _read_mem_snapshot(),
        "disk": disk_payload,
        "load_average": list(os.getloadavg()) if hasattr(os, "getloadavg") else None,
    }
    if include_gpu:
        payload["gpu"] = _gpu_snapshot()
    return _json(payload)


@register_tool(
    "system_port_snapshot",
    "Check selected localhost service ports. Physical services are probed by "
    "TCP; TQ remote route ports are reported from the bridge proxy registry "
    "because they are virtual identifiers and do not own listeners.",
    category="system",
)
def system_port_snapshot(
    ports: str = "8080,8081,9090",
    host: str = "127.0.0.1",
    timeout_ms: int = 250,
) -> str:
    timeout = _bounded_int(timeout_ms, 250, 25, 3000) / 1000.0
    parsed_ports = []
    for token in re.split(r"[\s,;]+", str(ports or "")):
        if not token:
            continue
        port = _bounded_int(token, -1, -1, 65535)
        if port >= 0:
            parsed_ports.append(port)
    parsed_ports = parsed_ports[:64]
    results = []
    for port in parsed_ports:
        start = time.time()
        remote_route = None
        if str(host or "").strip().lower() in {
            "127.0.0.1", "localhost", "::1",
        }:
            try:
                from remote_api.services import lookup_by_port
                remote_route = lookup_by_port(port)
            except (ImportError, RuntimeError, TypeError, ValueError):
                remote_route = None
        if remote_route:
            availability = str(
                remote_route.get("availability") or "ready"
            ).strip().lower()
            route_ready = availability == "ready"
            results.append({
                "host": host,
                "port": port,
                "open": route_ready,
                "connect_code": None,
                "elapsed_ms": int((time.time() - start) * 1000),
                "transport": "bridge_proxy",
                "direct_listener_expected": False,
                "route_ready": route_ready,
                "availability": availability,
                "availability_reason": str(
                    remote_route.get("availability_reason") or ""
                )[:240],
                "provider": str(remote_route.get("provider") or "")[:80],
                "model": str(remote_route.get("model") or "")[:160],
            })
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            code = sock.connect_ex((host, port))
        results.append(
            {
                "host": host,
                "port": port,
                "open": code == 0,
                "connect_code": code,
                "elapsed_ms": int((time.time() - start) * 1000),
                "transport": "tcp_listener",
                "direct_listener_expected": True,
            }
        )
    return _json({"ok": True, "ports": results})


@register_tool(
    "system_process_snapshot",
    "Return a bounded process list filtered by text. Use to check for "
    "bridge/model/browser processes without broad host inspection.",
    category="system",
)
def system_process_snapshot(query: str = "", limit: int = 50) -> str:
    limit = _bounded_int(limit, 50, 1, 200)
    query_l = str(query or "").lower()
    if os.name == "nt":
        cmd = ["tasklist", "/FO", "CSV", "/NH"]
    else:
        cmd = ["ps", "-eo", "pid,ppid,comm,args"]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _json({"ok": False, "error": str(exc), "processes": []})
    rows = []
    if os.name == "nt":
        for row in csv.reader(proc.stdout.splitlines()):
            if not row:
                continue
            text = " ".join(row)
            if query_l and query_l not in text.lower():
                continue
            rows.append({"raw": text[:500]})
            if len(rows) >= limit:
                break
    else:
        for line in proc.stdout.splitlines()[1:]:
            if query_l and query_l not in line.lower():
                continue
            parts = line.split(None, 3)
            rows.append(
                {
                    "pid": parts[0] if len(parts) > 0 else "",
                    "ppid": parts[1] if len(parts) > 1 else "",
                    "command": parts[2] if len(parts) > 2 else "",
                    "args": parts[3][:500] if len(parts) > 3 else "",
                }
            )
            if len(rows) >= limit:
                break
    return _json({"ok": proc.returncode == 0, "query": query, "processes": rows})


def _tq_process_roles(processes: list[dict]) -> list[dict]:
    """Return a small, non-sensitive view of recognizable TQ processes."""
    signatures = (
        ("watchdog", ("bridge_watchdog.py",)),
        ("bridge", ("bridge.py",)),
        ("codex_runtime", ("codex_worker.py", "codex app-server")),
        ("grok_runtime", ("grok", "agent_runtimes")),
        ("delegation", ("native_delegation_mcp_server",)),
    )
    seen: set[tuple[str, str]] = set()
    result: list[dict] = []
    for row in processes:
        if not isinstance(row, dict):
            continue
        haystack = " ".join(
            str(row.get(key) or "")
            for key in ("command", "args", "raw")
        ).lower()
        for role, needles in signatures:
            if not any(needle in haystack for needle in needles):
                continue
            pid = str(row.get("pid") or "")
            identity = (role, pid)
            if identity in seen:
                break
            seen.add(identity)
            result.append({"role": role, "pid": pid or None})
            break
        if len(result) >= 24:
            break
    return result


@register_tool(
    "system_health_snapshot",
    "Return one bounded, read-only TQ health snapshot containing CPU, RAM, "
    "GPUs, bridge readiness, recognizable TQ processes, managed services, "
    "and the loaded route summary. Prefer this single tool for short TQ "
    "health questions instead of separate resource, process, port, and "
    "fleet calls. RAM includes precomputed GiB values; report those directly "
    "instead of estimating from raw bytes.",
    category="system",
)
def system_health_snapshot(include_routes: bool = True) -> str:
    """Combine common health probes so one model/tool round trip is enough."""
    try:
        resources = json.loads(system_resource_snapshot(include_gpu=True))
    except (TypeError, json.JSONDecodeError):
        resources = {"ok": False, "error": "resource snapshot returned invalid JSON"}

    try:
        process_payload = json.loads(system_process_snapshot(query="", limit=200))
        tq_processes = _tq_process_roles(process_payload.get("processes") or [])
    except (TypeError, json.JSONDecodeError):
        tq_processes = []

    try:
        bridge_payload = json.loads(system_port_snapshot(
            ports="10090", host="127.0.0.1", timeout_ms=150,
        ))
        bridge_ports = bridge_payload.get("ports") or []
        bridge_ready = bool(bridge_ports and bridge_ports[0].get("open"))
    except (TypeError, json.JSONDecodeError):
        bridge_ready = False

    managed_services: list[dict] = []
    try:
        from shared.service_facade import get_all_services
        for name, info in sorted((get_all_services() or {}).items()):
            if len(managed_services) >= 64:
                break
            managed_services.append({
                "name": str(name)[:160],
                "status": str((info or {}).get("status") or "unknown")[:40],
            })
    except (ImportError, AttributeError, OSError, RuntimeError, TypeError):
        managed_services = []

    routes: list[dict] = []
    if include_routes:
        try:
            from agent.agent_router import fleet
            for endpoint in fleet.list_active()[:128]:
                routes.append({
                    "port": int(getattr(endpoint, "port", 0) or 0),
                    "model": str(getattr(endpoint, "model_name", "") or "")[:160],
                    "status": str(getattr(endpoint, "status", "unknown") or "unknown")[:40],
                    "provider": str(
                        (getattr(endpoint, "load_config", None) or {}).get("provider") or ""
                    )[:80],
                })
        except (ImportError, AttributeError, RuntimeError, TypeError, ValueError):
            routes = []

    return _json({
        "ok": bool(resources.get("ok", True)) and bridge_ready,
        "resources": resources,
        "bridge": {"host": "127.0.0.1", "port": 10090, "ready": bridge_ready},
        "tq_processes": tq_processes,
        "managed_services": managed_services,
        "routes": {
            "included": bool(include_routes),
            "count": len(routes),
            "ready_count": sum(1 for route in routes if route["status"] == "ready"),
            "items": routes,
        },
    })


def _tail_text(path: Path, lines: int, max_bytes: int) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > max_bytes:
                handle.seek(max(0, size - max_bytes))
            data = handle.read(max_bytes)
    except OSError as exc:
        return f"<error reading {path}: {exc}>"
    text = data.decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])


@register_tool(
    "system_app_log_tail",
    "Read the tail of an allowed log file, or summarize recent app/codex logs "
    "when no path is provided. Bounded to avoid large log dumps.",
    category="system",
)
def system_app_log_tail(path: str = "", lines: int = 80, max_bytes: int = 200000) -> str:
    lines = _bounded_int(lines, 80, 1, 500)
    max_bytes = _bounded_int(max_bytes, 200000, 1024, 2_000_000)
    if path:
        target, error = _resolve_path(path)
        if error:
            return _json({"ok": False, "error": error})
        if not target or not target.is_file():
            return _json({"ok": False, "error": f"log file not found: {path}"})
        return _json(
            {
                "ok": True,
                "files": [
                    {
                        "path": _posixish(str(target)),
                        "size_bytes": target.stat().st_size,
                        "tail": _tail_text(target, lines, max_bytes),
                    }
                ],
            }
        )

    candidates = []
    app_root = Path(_app_root_for_host())
    for folder in (app_root, app_root / "codex", app_root / "cache", Path("/tmp")):
        if not folder.exists() or not folder.is_dir():
            continue
        try:
            candidates.extend(p for p in folder.glob("*.log") if p.is_file())
        except OSError:
            continue
    candidates = sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)[:8]
    files = [
        {
            "path": _posixish(str(p)),
            "size_bytes": p.stat().st_size,
            "tail": _tail_text(p, min(lines, 40), max_bytes),
        }
        for p in candidates
    ]
    return _json({"ok": True, "files": files})


@register_tool(
    "system_cache_report",
    "Summarize cache-like directories, total size, file counts, and largest "
    "entries. Read-only; use before deciding whether cleanup is needed.",
    category="system",
)
def system_cache_report(
    paths: str = "cache,codex,__pycache__,.pytest_cache",
    max_entries: int = 80,
) -> str:
    max_entries = _bounded_int(max_entries, 80, 1, 500)
    app_root = Path(_app_root_for_host())
    reports = []
    for raw in re.split(r"[\n,;]+", str(paths or "")):
        raw = raw.strip()
        if not raw:
            continue
        normalized = _validate_agent_path(raw)
        if not normalized:
            normalized = _validate_agent_path(_posixish(str(app_root / raw)))
        if not normalized:
            reports.append({"path": raw, "ok": False, "error": "outside allowlist"})
            continue
        root = Path(normalized)
        if not root.exists():
            reports.append({"path": _posixish(str(root)), "ok": True, "exists": False})
            continue
        total = 0
        count = 0
        largest = []
        for file_path in _iter_files(root, max_files=20_000, max_depth=12, include_hidden=True):
            try:
                size = file_path.stat().st_size
            except OSError:
                continue
            total += size
            count += 1
            largest.append((size, file_path))
        largest = sorted(largest, reverse=True, key=lambda item: item[0])[:max_entries]
        reports.append(
            {
                "path": _posixish(str(root)),
                "ok": True,
                "exists": True,
                "file_count": count,
                "total_bytes": total,
                "largest": [
                    {"path": _rel(root, p), "bytes": size}
                    for size, p in largest
                ],
            }
        )
    return _json({"ok": True, "reports": reports})


@register_tool(
    "system_download_status",
    "Inspect a model/download directory for incomplete files, lock/temp files, "
    "recent artifacts, and size totals. Read-only and bounded.",
    category="system",
)
def system_download_status(root: str = "/opt/models", max_files: int = 2000) -> str:
    max_files = _bounded_int(max_files, 2000, 10, 20_000)
    target, error = _resolve_path(root)
    if error:
        return _json({"ok": False, "error": error})
    if not target or not target.exists():
        return _json({"ok": True, "root": root, "exists": False})
    files = []
    incomplete = []
    total = 0
    scanned = 0
    extensions: dict[str, int] = {}
    for file_path in _iter_files(target, max_files=max_files, max_depth=10, include_hidden=True):
        try:
            stat = file_path.stat()
        except OSError:
            continue
        scanned += 1
        rel = _rel(target, file_path)
        suffix = file_path.name.lower()
        ext = file_path.suffix.lower() or "<none>"
        extensions[ext] = extensions.get(ext, 0) + 1
        total += stat.st_size
        row = {"path": rel, "bytes": stat.st_size, "mtime": int(stat.st_mtime)}
        files.append(row)
        if suffix.endswith(_INCOMPLETE_SUFFIXES):
            incomplete.append(row)
    files = sorted(files, key=lambda item: item["mtime"], reverse=True)[:80]
    return _json(
        {
            "ok": True,
            "root": _posixish(str(target)),
            "exists": True,
            "scanned_file_count": scanned,
            "total_bytes": total,
            "extensions": extensions,
            "incomplete": incomplete[:80],
            "recent": files,
        }
    )


@register_tool(
    "system_tool_inventory",
    "Return registered tool counts and names, optionally filtered by category "
    "or substring. Use to verify newly-built tools are available.",
    category="system",
)
def system_tool_inventory(category: str = "", filter: str = "", limit: int = 250) -> str:
    limit = _bounded_int(limit, 250, 1, 1000)
    tools = registry.list_tools(categories=category or None)
    needle = str(filter or "").lower()
    if needle:
        tools = [
            tool
            for tool in tools
            if needle in tool.get("name", "").lower()
            or needle in tool.get("description", "").lower()
        ]
    by_category: dict[str, int] = {}
    for tool in tools:
        cat = tool.get("category") or "uncategorized"
        by_category[cat] = by_category.get(cat, 0) + 1
    return _json(
        {
            "ok": True,
            "total": len(tools),
            "by_category": by_category,
            "tools": tools[:limit],
            "truncated": len(tools) > limit,
        }
    )


@register_tool(
    "system_workspace_manifest",
    "Return a bounded manifest for a project directory: file counts, extension "
    "counts, largest files, and a shallow tree sample.",
    category="system",
)
def system_workspace_manifest(
    root: str = "/opt/app",
    max_files: int = 800,
    max_depth: int = 4,
    include_hidden: bool = False,
) -> str:
    max_files = _bounded_int(max_files, 800, 1, 5000)
    max_depth = _bounded_int(max_depth, 4, 0, 12)
    target, error = _resolve_path(root)
    if error:
        return _json({"ok": False, "error": error})
    if not target or not target.exists():
        return _json({"ok": True, "root": root, "exists": False})
    files = []
    extension_counts: dict[str, int] = {}
    largest = []
    for file_path in _iter_files(target, max_files=max_files, max_depth=max_depth, include_hidden=include_hidden):
        try:
            size = file_path.stat().st_size
        except OSError:
            size = 0
        rel = _rel(target, file_path)
        ext = file_path.suffix.lower() or "<none>"
        extension_counts[ext] = extension_counts.get(ext, 0) + 1
        files.append(rel)
        largest.append((size, rel))
    largest = sorted(largest, reverse=True, key=lambda item: item[0])[:25]
    return _json(
        {
            "ok": True,
            "root": _posixish(str(target)),
            "exists": True,
            "file_count": len(files),
            "extension_counts": extension_counts,
            "sample_files": files[:200],
            "largest": [{"path": rel, "bytes": size} for size, rel in largest],
        }
    )


@register_tool(
    "system_text_search",
    "Search text files under an allowed directory with strict file and match "
    "limits. Use instead of broad recursive shell searches.",
    category="system",
)
def system_text_search(
    root: str,
    query: str,
    glob: str = "",
    max_matches: int = 100,
    max_files: int = 2000,
    case_sensitive: bool = False,
) -> str:
    if not str(query or ""):
        return _json({"ok": False, "error": "query is required"})
    max_matches = _bounded_int(max_matches, 100, 1, 1000)
    max_files = _bounded_int(max_files, 2000, 1, 10_000)
    target, error = _resolve_path(root)
    if error:
        return _json({"ok": False, "error": error})
    if not target or not target.exists():
        return _json({"ok": True, "root": root, "exists": False, "matches": []})
    needle = query if case_sensitive else query.lower()
    matches = []
    scanned = 0
    for file_path in _iter_files(target, max_files=max_files, max_depth=12, include_hidden=False):
        if glob and not fnmatch.fnmatch(_rel(target, file_path), glob):
            continue
        if file_path.suffix.lower() in _BINARY_EXTS:
            continue
        scanned += 1
        try:
            data = file_path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:4096]:
            continue
        text = data[:1_000_000].decode("utf-8", errors="replace")
        for line_no, line in enumerate(text.splitlines(), start=1):
            haystack = line if case_sensitive else line.lower()
            if needle in haystack:
                matches.append(
                    {
                        "path": _rel(target, file_path),
                        "line": line_no,
                        "preview": html.escape(line.strip()[:300]),
                    }
                )
                if len(matches) >= max_matches:
                    return _json(
                        {
                            "ok": True,
                            "root": _posixish(str(target)),
                            "scanned_files": scanned,
                            "matches": matches,
                            "truncated": True,
                        }
                    )
    return _json(
        {
            "ok": True,
            "root": _posixish(str(target)),
            "scanned_files": scanned,
            "matches": matches,
            "truncated": False,
        }
    )


_HTML_REF_RE = re.compile(
    r"""(?:href|src)\s*=\s*["']([^"']+)["']""",
    re.IGNORECASE,
)
_CSS_URL_RE = re.compile(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", re.IGNORECASE)
_JS_LOCAL_RE = re.compile(
    r"""(?:fetch|import)\(\s*["']([^"':?#]+(?:\.[A-Za-z0-9]{1,8})(?:[#?][^"']*)?)["']\s*\)"""
)


def _is_external_ref(ref: str) -> bool:
    stripped = ref.strip()
    return (
        not stripped
        or stripped.startswith("#")
        or stripped.startswith("data:")
        or stripped.startswith("mailto:")
        or stripped.startswith("tel:")
        or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", stripped) is not None
        or stripped.startswith("//")
    )


def _clean_ref(ref: str) -> str:
    return ref.split("#", 1)[0].split("?", 1)[0].strip()


@register_tool(
    "system_local_ref_audit",
    "Audit local HTML/CSS/JS references under a project directory and report "
    "missing files. Use after generated sites or canvas artifacts are written.",
    category="system",
)
def system_local_ref_audit(root: str, entry: str = "", max_files: int = 500) -> str:
    max_files = _bounded_int(max_files, 500, 1, 5000)
    target, error = _resolve_path(root)
    if error:
        return _json({"ok": False, "error": error})
    if not target or not target.exists():
        return _json({"ok": True, "root": root, "exists": False, "missing": []})
    if entry:
        entry_path = _safe_child(target, entry)
        if not entry_path or not entry_path.exists():
            return _json({"ok": False, "error": f"entry not found under root: {entry}"})
        candidates = [entry_path]
    else:
        candidates = [
            p
            for p in _iter_files(target, max_files=max_files, max_depth=12, include_hidden=False)
            if p.suffix.lower() in {".html", ".htm", ".css", ".js", ".mjs"}
        ]
    checked = []
    missing = []
    for file_path in candidates[:max_files]:
        try:
            text = file_path.read_text("utf-8", errors="replace")
        except OSError:
            continue
        refs = []
        if file_path.suffix.lower() in {".html", ".htm"}:
            refs.extend(_HTML_REF_RE.findall(text))
        if file_path.suffix.lower() in {".html", ".htm", ".css"}:
            refs.extend(_CSS_URL_RE.findall(text))
        if file_path.suffix.lower() in {".js", ".mjs"}:
            refs.extend(_JS_LOCAL_RE.findall(text))
        for ref in refs:
            if _is_external_ref(ref):
                continue
            clean = _clean_ref(ref)
            if not clean:
                continue
            checked.append({"from": _rel(target, file_path), "ref": ref})
            dest = (file_path.parent / clean).resolve(strict=False)
            try:
                root_real = _posixish(target.resolve(strict=False))
                dest_real = _posixish(dest.resolve(strict=False))
            except OSError:
                continue
            if not (dest_real == root_real or dest_real.startswith(root_real.rstrip("/") + "/")):
                missing.append({"from": _rel(target, file_path), "ref": ref, "reason": "escapes_root"})
                continue
            if not dest.exists():
                missing.append({"from": _rel(target, file_path), "ref": ref, "reason": "missing"})
    return _json(
        {
            "ok": True,
            "root": _posixish(str(target)),
            "checked_ref_count": len(checked),
            "missing": missing,
            "missing_count": len(missing),
        }
    )
