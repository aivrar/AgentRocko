"""Owned native lifecycle for the configured creator-suite applications.

The API mesh discovers services; this module owns the missing native-window
boundary.  Launch targets are fixed here, never supplied by a model.  A start
records the exact Windows process set and discovery instance it created so a
later stop cannot terminate an unrelated user application.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from agent.agent_errors import CODE_BLOCKED, CODE_UPSTREAM, CODE_VALIDATION, ToolError
from agent.agent_tools import register_tool
from tools.media_mesh_tools import (
    _APP_ALIASES,
    _auth_headers,
    _candidate_base_urls,
    _companion_instance_catalog,
    _resolve_app,
    _status_probe,
    _windows_companion_transport_candidates,
)


_APP_SPECS: dict[str, dict[str, Any]] = {
    "video": {
        "label": "Video Maker Editor (portable native)",
        "executable": r"E:\video-maker-editor-portable-test\VideoMakerEditor.exe",
        "process_prefixes": ["E:\\video-maker-editor-portable-test\\"],
        "registry_hint": "video-maker-editor-portable-test",
        "requires_discovery_instance": True,
    },
    "omni": {
        "label": "Omni Studio",
        "executable": r"E:\linux\template\app\apps\Omni_Studio\linux_template.exe",
        "process_prefixes": ["E:\\linux\\template\\app\\apps\\Omni_Studio\\"],
        "registry_hint": "omni_studio",
        "requires_discovery_instance": False,
    },
    "tts": {
        "label": "TTS Server",
        "executable": r"E:\tts_server\TTSServer.exe",
        "process_prefixes": ["E:\\tts_server\\"],
        "registry_hint": "tts_server",
        "requires_discovery_instance": False,
    },
    "mediabuddy": {
        "label": "MediaBuddy",
        "executable": r"E:\ImageBuddy\src-tauri\target\release\mediabuddy.exe",
        "process_prefixes": ["E:\\ImageBuddy\\"],
        "registry_hint": "mediabuddy",
        "requires_discovery_instance": False,
    },
}

_OWNED: dict[tuple[str, str], dict[str, Any]] = {}


def _normalize_app_type(app_name: str) -> str:
    key = " ".join(str(app_name or "").strip().lower().replace("-", " ").replace("_", " ").split())
    app_type = _APP_ALIASES.get(key, key)
    if app_type not in _APP_SPECS:
        raise ToolError(
            CODE_VALIDATION,
            "app is not in the guarded native launch catalog",
            {"app_name": app_name, "allowed": sorted(_APP_SPECS)},
        )
    return app_type


def _powershell_executable() -> str:
    if os.name == "nt":
        return "powershell.exe"
    candidate = Path("/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
    if candidate.is_file():
        return str(candidate)
    raise ToolError(CODE_UPSTREAM, "Windows PowerShell interop is unavailable")


def _ps_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _powershell_json(script: str, timeout_s: float = 20.0) -> Any:
    try:
        completed = subprocess.run(
            [
                _powershell_executable(),
                "-NoLogo", "-NoProfile", "-NonInteractive",
                "-Command", script,
            ],
            capture_output=True,
            text=True,
            timeout=max(2.0, min(float(timeout_s), 120.0)),
            stdin=subprocess.DEVNULL,
        )
    except Exception as exc:
        raise ToolError(CODE_UPSTREAM, f"Windows lifecycle command failed: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[-1000:]
        raise ToolError(CODE_UPSTREAM, "Windows lifecycle command failed", {"detail": detail})
    raw = (completed.stdout or "").strip().lstrip("\ufeff")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ToolError(
            CODE_UPSTREAM,
            "Windows lifecycle command returned malformed JSON",
            {"detail": raw[-1000:]},
        ) from exc


def _all_windows_processes() -> list[dict[str, Any]]:
    payload = _powershell_json(
        "@(Get-CimInstance Win32_Process | "
        "Where-Object {$_.ExecutablePath} | "
        "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CreationDate) | "
        "ConvertTo-Json -Compress"
    )
    if payload is None:
        return []
    return [payload] if isinstance(payload, dict) else [row for row in payload if isinstance(row, dict)]


def _matching_processes(app_type: str) -> list[dict[str, Any]]:
    prefixes = [str(value).casefold() for value in _APP_SPECS[app_type]["process_prefixes"]]
    return [
        row for row in _all_windows_processes()
        if any(str(row.get("ExecutablePath") or "").casefold().startswith(prefix) for prefix in prefixes)
    ]


def _process_identity(row: dict[str, Any]) -> dict[str, Any]:
    """Return the fields needed to reject PID reuse at the stop boundary."""
    return {
        "pid": int(row["ProcessId"]),
        "executable_path": str(row.get("ExecutablePath") or "").casefold(),
        "creation_date": str(row.get("CreationDate") or ""),
    }


def _same_process_identity(recorded: dict[str, Any], current: dict[str, Any]) -> bool:
    """Require PID, executable path, and creation time to remain identical."""
    return (
        int(recorded.get("pid") or 0) == int(current.get("pid") or 0)
        and bool(recorded.get("executable_path"))
        and recorded.get("executable_path") == current.get("executable_path")
        and bool(recorded.get("creation_date"))
        and recorded.get("creation_date") == current.get("creation_date")
    )


def _launch_native(app_type: str) -> int:
    executable = str(_APP_SPECS[app_type]["executable"])
    if os.name == "nt" and not Path(executable).is_file():
        raise ToolError(CODE_VALIDATION, "configured native executable is missing", {"path": executable})
    payload = _powershell_json(
        "$p=Start-Process -FilePath " + _ps_literal(executable) + " -PassThru; "
        "@{pid=$p.Id;name=$p.ProcessName} | ConvertTo-Json -Compress",
        timeout_s=30.0,
    )
    if not isinstance(payload, dict) or not payload.get("pid"):
        raise ToolError(CODE_UPSTREAM, "native launcher did not return a process ID")
    return int(payload["pid"])


def _stop_processes(pids: list[int]) -> None:
    safe = sorted({int(pid) for pid in pids if int(pid) > 0})
    if not safe:
        return
    literal = ",".join(str(pid) for pid in safe)
    _powershell_json(
        "$ids=@(" + literal + "); "
        "foreach($id in $ids){$p=Get-Process -Id $id -ErrorAction SilentlyContinue; "
        "if($p){$null=$p.CloseMainWindow()}}; Start-Sleep -Milliseconds 1500; "
        "foreach($id in $ids){if(Get-Process -Id $id -ErrorAction SilentlyContinue){Stop-Process -Id $id}}; "
        "@{stopped=$ids} | ConvertTo-Json -Compress",
        timeout_s=20.0,
    )


def _catalog_instances(app_type: str) -> list[dict[str, Any]]:
    app = _resolve_app(app_type)
    return _companion_instance_catalog(app, app_type)


def _preferred_discovery_instances(app_type: str) -> list[dict[str, Any]]:
    hint = str(_APP_SPECS[app_type].get("registry_hint") or "").casefold()
    actual = [
        item for item in _catalog_instances(app_type)
        if str(item.get("instance_id") or "") != "configured"
    ]
    if not hint:
        return actual
    hinted = [
        item for item in actual
        if hint in str(item.get("source") or "").casefold()
        or hint in str(item.get("app_dir") or "").casefold()
    ]
    return hinted or actual


def _probe_instance(app_type: str, instance_id: str, timeout_s: float) -> dict[str, Any]:
    app = _resolve_app(app_type)
    raw = _candidate_base_urls(app, app_type, instance_id)
    candidates = _windows_companion_transport_candidates(raw, app_type)
    attempts: list[dict[str, Any]] = []
    for base in candidates:
        try:
            auth, source = _auth_headers(app, app_type, base, timeout_s=min(timeout_s, 5.0))
            status = _status_probe(app, app_type, base, auth, min(timeout_s, 5.0))
        except ToolError as exc:
            attempts.append({"base_url": base, "ok": False, "error": exc.message})
            continue
        reachable = bool(status.get("reachable"))
        attempts.append({"base_url": base, "ok": reachable})
        if reachable:
            return {
                "ok": True,
                "instance_id": instance_id,
                "base_url": base,
                "auth_source": source,
                "attempts": attempts,
            }
    return {"ok": False, "instance_id": instance_id, "attempts": attempts}


def _running_native_instance(app_type: str, timeout_s: float) -> dict[str, Any] | None:
    if not _matching_processes(app_type):
        return None
    for item in _preferred_discovery_instances(app_type):
        instance_id = str(item.get("instance_id") or "")
        probe = _probe_instance(app_type, instance_id, timeout_s)
        if probe.get("ok"):
            owned = _OWNED.get((app_type, instance_id))
            if owned is not None:
                return {
                    **owned,
                    **item,
                    **probe,
                    "owned": True,
                    "reused": True,
                }
            return {**item, **probe, "owned": False, "reused": True}
    if not _APP_SPECS[app_type].get("requires_discovery_instance"):
        probe = _probe_instance(app_type, "configured", timeout_s)
        if probe.get("ok"):
            owned = _OWNED.get((app_type, "configured"))
            if owned is not None:
                return {**owned, **probe, "owned": True, "reused": True}
            return {**probe, "owned": False, "reused": True}
    return None


def _start_owned(app_type: str, timeout_s: float) -> dict[str, Any]:
    existing = _running_native_instance(app_type, min(timeout_s, 5.0))
    if existing is not None:
        return existing

    before_pids = {int(row["ProcessId"]) for row in _matching_processes(app_type)}
    if before_pids:
        # A native window can become visible before its bridge writes the
        # discovery record.  Launching another copy during that interval is
        # exactly the wrong recovery: the operator sees duplicate windows and
        # a later registry write can pin the agent to either one.  Wait for the
        # already-running process, then fail closed if it never becomes ready.
        deadline = time.time() + max(5.0, min(float(timeout_s), 120.0))
        while time.time() < deadline:
            ready = _running_native_instance(app_type, min(timeout_s, 5.0))
            if ready is not None:
                return ready
            time.sleep(0.5)
        raise ToolError(
            CODE_UPSTREAM,
            "native app is already running but its API instance is not ready; "
            "refusing to launch a duplicate window",
            {"app_type": app_type, "process_ids": sorted(before_pids)},
        )
    before_instances = {
        str(item.get("instance_id") or ""): item
        for item in _preferred_discovery_instances(app_type)
    }
    launcher_pid = _launch_native(app_type)
    deadline = time.time() + max(10.0, min(float(timeout_s), 180.0))
    last_instances: list[dict[str, Any]] = []
    while time.time() < deadline:
        processes = _matching_processes(app_type)
        last_instances = _preferred_discovery_instances(app_type)
        current_pids = {int(row["ProcessId"]) for row in processes}
        owned_pids = current_pids - before_pids
        ordered = sorted(last_instances, key=lambda item: str(item.get("instance_id") or ""))
        for item in ordered:
            instance_id = str(item.get("instance_id") or "")
            if not instance_id:
                continue
            published_pid = item.get("pid")
            try:
                published_pid = int(published_pid) if published_pid is not None else None
            except (TypeError, ValueError):
                published_pid = None
            previous = before_instances.get(instance_id)
            republished = bool(
                previous is not None
                and item.get("updated_ns") is not None
                and previous.get("updated_ns") is not None
                and int(item["updated_ns"]) > int(previous["updated_ns"])
            )
            # Reachability does not prove that a registry row belongs to the
            # process just launched. Prefer the publisher PID, and never bind
            # an unchanged pre-existing row to a new native window.
            if published_pid is not None:
                if published_pid not in owned_pids:
                    continue
            elif _APP_SPECS[app_type].get("requires_discovery_instance"):
                continue
            elif previous is not None and not republished:
                continue
            probe = _probe_instance(app_type, instance_id, min(5.0, timeout_s))
            if not probe.get("ok"):
                continue
            owned_rows = [
                row for row in processes if int(row["ProcessId"]) in owned_pids
            ]
            record = {
                **item,
                **probe,
                "owned": True,
                "reused": False,
                "launcher_pid": launcher_pid,
                "process_ids": sorted(owned_pids),
                "process_identities": [_process_identity(row) for row in owned_rows],
                "baseline_process_ids": sorted(before_pids),
                "ui_kind": "native_windows",
            }
            _OWNED[(app_type, instance_id)] = record
            return record
        if processes and not _APP_SPECS[app_type].get("requires_discovery_instance"):
            probe = _probe_instance(app_type, "configured", min(5.0, timeout_s))
            if probe.get("ok"):
                current_pids = {int(row["ProcessId"]) for row in processes}
                record = {
                    **probe,
                    "owned": True,
                    "reused": False,
                    "launcher_pid": launcher_pid,
                    "process_ids": sorted(current_pids - before_pids),
                    "process_identities": [
                        _process_identity(row) for row in processes
                        if int(row["ProcessId"]) not in before_pids
                    ],
                    "baseline_process_ids": sorted(before_pids),
                    "ui_kind": "native_windows",
                }
                _OWNED[(app_type, "configured")] = record
                return record
        time.sleep(0.5)
    new_pids = sorted(
        {int(row["ProcessId"]) for row in _matching_processes(app_type)} - before_pids
    )
    if new_pids:
        _stop_processes(new_pids)
    raise ToolError(
        CODE_UPSTREAM,
        "native app launched but did not publish a reachable API instance",
        {
            "app_type": app_type,
            "launcher_pid": launcher_pid,
            "instances": [item.get("instance_id") for item in last_instances],
        },
    )


@register_tool(
    "suite_app_runtime",
    "List, start, pin, inspect, or stop an allowlisted native creator-suite app. "
    "Start reuses one healthy native window or launches exactly one and returns "
    "the API instance_id that every specialist call must retain.",
    category="apps",
    parallel_safe=False,
)
def suite_app_runtime(
    action: str,
    app_name: str = "video",
    instance_id: str = "",
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 120.0,
) -> str:
    """Manage one allowlisted native suite application and its API identity."""
    selected = str(action or "").strip().lower()
    if selected == "catalog":
        return json.dumps({
            "ok": True,
            "apps": [
                {
                    "app_type": key,
                    "label": spec["label"],
                    "executable": spec["executable"],
                    "ui_kind": "native_windows",
                }
                for key, spec in _APP_SPECS.items()
            ],
        }, ensure_ascii=False)
    app_type = _normalize_app_type(app_name)
    if selected == "instances":
        return json.dumps({
            "ok": True,
            "app_type": app_type,
            "native_processes": _matching_processes(app_type),
            "instances": _catalog_instances(app_type),
            "owned_instance_ids": [
                owned_id for (owned_type, owned_id) in _OWNED if owned_type == app_type
            ],
        }, ensure_ascii=False)
    if selected == "status":
        target = str(instance_id or "configured").strip()
        return json.dumps(_probe_instance(app_type, target, float(timeout_s)), ensure_ascii=False)
    if selected == "start":
        if not allow_mutation:
            raise ToolError(CODE_BLOCKED, "starting a native app requires allow_mutation=true")
        result = _start_owned(app_type, float(timeout_s))
        return json.dumps({"ok": True, "app_type": app_type, **result}, ensure_ascii=False)
    if selected == "stop":
        if not allow_mutation or not allow_destructive:
            raise ToolError(
                CODE_BLOCKED,
                "stopping a native app requires allow_mutation=true and allow_destructive=true",
            )
        target = str(instance_id or "").strip()
        record = _OWNED.get((app_type, target))
        if record is None:
            raise ToolError(
                CODE_BLOCKED,
                "refusing to stop an instance not launched by this TQ runtime",
                {"app_type": app_type, "instance_id": target},
            )
        recorded_identities = [
            item for item in record.get("process_identities") or []
            if isinstance(item, dict)
        ]
        if not recorded_identities:
            raise ToolError(
                CODE_BLOCKED,
                "refusing to stop an owned instance without exact process identities",
                {"app_type": app_type, "instance_id": target},
            )
        current = {
            identity["pid"]: identity
            for identity in map(_process_identity, _matching_processes(app_type))
        }
        owned_pids = sorted(
            int(identity["pid"])
            for identity in recorded_identities
            if int(identity.get("pid") or 0) in current
            and _same_process_identity(identity, current[int(identity["pid"])])
        )
        _stop_processes(owned_pids)
        _OWNED.pop((app_type, target), None)
        return json.dumps({
            "ok": True,
            "app_type": app_type,
            "instance_id": target,
            "stopped_process_ids": owned_pids,
        }, ensure_ascii=False)
    raise ToolError(
        CODE_VALIDATION,
        "unsupported suite runtime action",
        {"action": action, "allowed": ["catalog", "instances", "status", "start", "stop"]},
    )


__all__ = ["suite_app_runtime"]
