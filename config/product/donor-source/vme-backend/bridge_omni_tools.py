"""Whitelisted Omni Studio companion helpers for the AI orchestrator.

The video editor treats Omni Studio as an optional local companion. This module
does not expose arbitrary HTTP: every call goes through a fixed route allowlist,
uses loopback-only base URLs, bounds response size/time, and redacts the Omni
session token before returning data to prompts or UI callers.
"""
from __future__ import annotations

import copy
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import bridge_suite_companions
from bridge_reliability import env_float


OMNI_SCHEMA = "vme.ai.omni_tools"
DEFAULT_TIMEOUT = env_float("VME_OMNI_TOOL_TIMEOUT", 3.0, 0.5, 15.0)
ACTION_TIMEOUT = env_float("VME_OMNI_ACTION_TIMEOUT", 600.0, 5.0, 900.0)
PROBE_TIMEOUT = env_float("VME_OMNI_PROBE_TIMEOUT", 0.75, 0.25, 2.0)
MAX_RESPONSE_BYTES = 512 * 1024
MAX_LIST_ITEMS = 200
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
OMNI_READ_ROUTES = {
    "/api/live",
    "/api/status",
    "/api/session",
    "/api/capabilities",
    "/api/devices",
    "/api/setup/status",
    "/api/workers",
    "/v1/models",
    "/api/workflows",
    "/api/outputs",
    "/api/jobs",
    "/api/comfy/instances",
    "/api/comfy/models",
    "/api/comfy/nodes",
    "/api/ace_step/status",
    "/api/ace_step/state",
    "/api/ace_step/jobs",
    "/api/ace_step/progress",
    "/api/ace_step/enums",
    "/api/audio_lab/status",
    "/api/audio_lab/state",
    "/api/audio_lab/jobs",
    "/api/audio_lab/progress",
    "/api/audio_lab/samplers",
}
OMNI_ACTION_ROUTES = {
    "worker_spawn": ("POST", "/api/workers/spawn"),
    "worker_stop": ("DELETE", "/api/workers/{worker_id}"),
    "job_cancel": ("POST", "/api/jobs/{job_id}/cancel"),
    "workflow_run": ("POST", "/api/workflows/run"),
    "workflow_run_saved": ("POST", "/api/workflows/{filename}/run"),
    "ace_step_load": ("POST", "/api/ace_step/load"),
    "ace_step_unload": ("POST", "/api/ace_step/unload"),
    "ace_step_generate": ("POST", "/api/ace_step/generate"),
    "audio_lab_load": ("POST", "/api/audio_lab/load"),
    "audio_lab_unload": ("POST", "/api/audio_lab/unload"),
    "audio_lab_generate": ("POST", "/api/audio_lab/generate"),
}
OMNI_PREVIEW_ROUTES = {
    "POST /api/workflows/run": "queue_omni_workflow",
    "POST /api/workflows/{filename}/run": "queue_saved_omni_workflow",
    "POST /api/ace_step/generate": "generate_ace_step_audio",
    "POST /api/ace_step/generate-ranked": "generate_ranked_ace_step_audio",
    "POST /api/audio_lab/generate": "generate_audio_lab_audio",
    "POST /api/audio_lab/generate-ranked": "generate_ranked_audio_lab_audio",
    "POST /api/project/clips/add": "import_omni_output_to_timeline",
}

MEDIA_EXTENSIONS = {
    "video": {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"},
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"},
    "audio": {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"},
}


def _safe_text(value: Any, default: str = "", limit: int = 500) -> str:
    text = str(value if value is not None else default).strip()
    if not text:
        text = default
    return text[:limit]


def _limit_arg(args: dict[str, Any], default: int = MAX_LIST_ITEMS) -> int:
    try:
        return max(1, min(MAX_LIST_ITEMS, int(args.get("limit") or default)))
    except (TypeError, ValueError):
        return default


def _limited(value: Any, limit: int = MAX_LIST_ITEMS) -> Any:
    if isinstance(value, list):
        return copy.deepcopy(value[:limit])
    if isinstance(value, dict):
        out = copy.deepcopy(value)
        for key, item in list(out.items()):
            if isinstance(item, list):
                out[key] = item[:limit]
        return out
    return value


def _path_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


def _safe_relative_path(value: Any) -> str:
    text = _safe_text(value, "", 1000).replace("\\", "/")
    if not text or text.startswith("/") or ":" in text:
        return ""
    parts = [part for part in text.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        return ""
    return "/".join(parts)


def _guess_media_type(name: str) -> str:
    ext = Path(str(name or "")).suffix.lower()
    for media_type, extensions in MEDIA_EXTENSIONS.items():
        if ext in extensions:
            return media_type
    return "video"


def _output_name(item: dict[str, Any], fallback: str) -> str:
    for key in ("name", "filename", "file", "path", "local_path", "relative_path", "url"):
        value = _safe_text(item.get(key), "", 1000)
        if value:
            return Path(value.replace("\\", "/")).name or fallback
    return fallback


def _contained_output_path(item: dict[str, Any], trusted_root: str) -> tuple[str, list[str]]:
    warnings: list[str] = []
    root_text = _safe_text(trusted_root, "", 1000)
    for key in ("local_path", "path", "file"):
        candidate = _safe_text(item.get(key), "", 1000)
        if not candidate:
            continue
        rel = _safe_relative_path(candidate)
        if rel:
            return rel, warnings
        if not root_text:
            warnings.append(f"absolute output path requires trusted_output_root: {key}")
            continue
        root = Path(root_text)
        path = Path(candidate)
        if not path.is_absolute():
            path = root / candidate
        if _path_inside(path, root):
            return str(path), warnings
        warnings.append(f"rejected output path outside trusted_output_root: {key}")
    url = _safe_text(item.get("url") or item.get("download_url"), "", 1000)
    if url:
        if url.startswith("/api/outputs/") or _is_loopback_url(url):
            return url, warnings
        warnings.append("rejected non-loopback output URL")
    return "", warnings


def _is_loopback_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.strip("[]").lower()
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return bool(socket.gethostbyname(host).startswith("127."))
    except OSError:
        return False


def _redact(value: Any, secrets: list[str] | tuple[str, ...] = ()) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if lowered in {"token", "api_token", "access_token", "_auth_token"}:
                out[key] = "***" if item else ""
            else:
                out[key] = _redact(item, secrets)
        return out
    if isinstance(value, list):
        return [_redact(item, secrets) for item in value]
    if isinstance(value, str):
        text = value
        for secret in secrets:
            if secret:
                text = text.replace(str(secret), "***")
        return text
    return value


def _safe_companion_item(item: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {}
    return _redact(item)


def _candidate_from_catalog() -> dict[str, Any] | None:
    catalog = bridge_suite_companions.companion_catalog()
    for item in catalog.get("companions") or []:
        if isinstance(item, dict) and item.get("id") == "omni_studio":
            return item
    return None


def _resolve_base_url(args: dict[str, Any]) -> tuple[str, dict[str, Any] | None, list[str]]:
    warnings: list[str] = []
    explicit = _safe_text(args.get("base_url"), "", 1000)
    if explicit:
        if _is_loopback_url(explicit):
            return explicit.rstrip("/"), None, warnings
        return "", None, [f"rejected non-loopback Omni base_url: {explicit}"]
    companion = _candidate_from_catalog()
    base_url = _safe_text((companion or {}).get("base_url"), "", 1000)
    if not base_url:
        return "", companion, ["Omni Studio companion is not registered"]
    if not _is_loopback_url(base_url):
        return "", companion, [f"rejected non-loopback Omni registry URL: {base_url}"]
    return base_url.rstrip("/"), companion, warnings


def _json_request(base_url: str, path: str, *,
                  token: str = "", header: str = "X-Omni-Token",
                  timeout: float = DEFAULT_TIMEOUT,
                  query: dict[str, Any] | None = None) -> tuple[int, Any]:
    if path not in OMNI_READ_ROUTES:
        raise ValueError(f"Omni route is not allowlisted: {path}")
    url = base_url.rstrip("/") + path
    if query:
        safe_query = {
            str(key): str(value)
            for key, value in query.items()
            if value not in (None, "")
        }
        if safe_query:
            url += "?" + urllib.parse.urlencode(safe_query)
    headers = {"Accept": "application/json"}
    if token and header:
        headers[header] = token
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RuntimeError("Omni response exceeded safety limit")
        if not raw:
            return int(getattr(resp, "status", 200)), {}
        text = raw.decode("utf-8", errors="replace")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = {"raw": text[:2000]}
        return int(getattr(resp, "status", 200)), data


def _json_action_request(base_url: str, method: str, path: str, body: dict[str, Any], *,
                         token: str, header: str, timeout: float = ACTION_TIMEOUT) -> tuple[int, Any]:
    allowed = False
    for allowed_method, template in OMNI_ACTION_ROUTES.values():
        if method != allowed_method:
            continue
        pattern = "^" + re.sub(r"\\\{[a-z_]+\\\}", r"[A-Za-z0-9_.-]+", re.escape(template)) + "$"
        if re.fullmatch(pattern, path):
            allowed = True
            break
    if not allowed:
        raise ValueError(f"Omni action route is not allowlisted: {method} {path}")
    url = base_url.rstrip("/") + path
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token and header:
        headers[header] = token
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if method != "DELETE" or body else None
    req = urllib.request.Request(url, headers=headers, data=data, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RuntimeError("Omni response exceeded safety limit")
        if not raw:
            return int(getattr(resp, "status", 200)), {}
        text = raw.decode("utf-8", errors="replace")
        try:
            result = json.loads(text)
        except json.JSONDecodeError:
            result = {"raw": text[:2000]}
        return int(getattr(resp, "status", 200)), result


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _find_variant_record(value: Any, variant_id: str) -> dict[str, Any]:
    if isinstance(value, dict):
        if str(value.get("variant_id") or "") == variant_id:
            return value
        for item in value.values():
            found = _find_variant_record(item, variant_id)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_variant_record(item, variant_id)
            if found:
                return found
    return {}


def _vram_from_record(record: dict[str, Any]) -> float:
    direct = _number(record.get("vram_gb"), 0.0)
    if direct > 0:
        return direct
    text = str(record.get("vram") or "")
    matches = [float(item) for item in re.findall(r"(\d+(?:\.\d+)?)\s*GB", text, flags=re.IGNORECASE)]
    return min(matches) if matches else 0.0


def gpu_placement(args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Select a GPU only after checking live free VRAM and model metadata."""
    body = args if isinstance(args, dict) else {}
    devices_result = read_endpoint("/api/devices", body)
    setup_result = read_endpoint("/api/setup/status", body)
    devices_data = devices_result.get("data") if isinstance(devices_result.get("data"), dict) else {}
    devices = devices_data.get("devices") if isinstance(devices_data.get("devices"), list) else []
    setup_data = setup_result.get("data") if isinstance(setup_result.get("data"), dict) else {}
    # ``model`` is the general-purpose orchestrator alias advertised by
    # omni.gpu.place.  Keep the subsystem-specific names for direct Audio Lab
    # and ACE-Step callers, but make every declared spelling resolve to the
    # same setup-metadata lookup.
    variant = _safe_text(
        body.get("variant")
        or body.get("model_variant")
        or body.get("sa_variant")
        or body.get("model"),
        "",
        160,
    )
    record = _find_variant_record(setup_data, variant) if variant else {}
    estimated = _number(body.get("estimated_vram_gb"), 0.0) or _vram_from_record(record)
    companion_overhead_gb = 0.0
    if body.get("sa_variant"):
        clap_variant = _safe_text(body.get("clap_variant"), "larger-clap-general", 160)
        clap_record = _find_variant_record(setup_data, clap_variant)
        companion_overhead_gb = _vram_from_record(clap_record) or 2.0
        estimated += companion_overhead_gb
    lm_variant = _safe_text(body.get("lm_variant"), "", 160)
    lm_record = _find_variant_record(setup_data, lm_variant) if lm_variant else {}
    if lm_record:
        estimated += _vram_from_record(lm_record)
    reserve_gb = max(1.0, _number(body.get("reserve_vram_gb"), 1.5))
    required = estimated + reserve_gb if estimated > 0 else 0.0
    preferred = _safe_text(body.get("device"), "", 80)
    candidates: list[dict[str, Any]] = []
    for item in devices:
        if not isinstance(item, dict) or not str(item.get("id") or "").startswith("cuda:"):
            continue
        free_gb = _number(item.get("vram_free_mb"), 0.0) / 1024.0
        candidates.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "free_vram_gb": round(free_gb, 2),
            "total_vram_gb": round(_number(item.get("vram_total_mb"), 0.0) / 1024.0, 2),
            "fits": bool(required and free_gb >= required),
            "workers": item.get("workers") or [],
            "comfy_instances": item.get("comfy_instances") or [],
        })
    candidates.sort(key=lambda item: -item["free_vram_gb"])
    fitting = [item for item in candidates if item["fits"]]
    if preferred:
        selected = next((item for item in fitting if item["id"] == preferred), None)
    else:
        selected = min(fitting, key=lambda item: item["free_vram_gb"], default=None)
    return {
        "ok": bool(selected),
        "policy": "live_free_vram_plus_reserve",
        "selection_strategy": "preferred_device_else_smallest_safe_fit",
        "variant": variant,
        "lm_variant": lm_variant,
        "variant_metadata": _redact(record),
        "estimated_model_vram_gb": round(estimated, 2) if estimated else None,
        "companion_overhead_vram_gb": round(companion_overhead_gb, 2) if companion_overhead_gb else 0,
        "reserve_vram_gb": reserve_gb,
        "required_free_vram_gb": round(required, 2) if required else None,
        "selected_device": selected,
        "candidates": candidates,
        "errors": (
            [] if selected else
            ["model VRAM estimate is unavailable; supply estimated_vram_gb"] if not estimated else
            [f"no GPU has the required {required:.2f} GB free including reserve"]
        ),
        "warnings": list(devices_result.get("warnings") or []) + list(setup_result.get("warnings") or []),
    }


def _session(base_url: str, *, timeout: float = DEFAULT_TIMEOUT) -> tuple[dict[str, Any], list[str]]:
    try:
        _status, data = _json_request(base_url, "/api/session", timeout=timeout)
    except Exception as exc:
        return {}, [f"Omni session unavailable: {exc}"]
    if not isinstance(data, dict):
        return {}, ["Omni session response was not an object"]
    return data, []


def _request_with_session(base_url: str, path: str, *,
                          query: dict[str, Any] | None = None,
                          timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    session, warnings = _session(base_url)
    return _request_with_known_session(
        base_url,
        path,
        session=session,
        warnings=warnings,
        query=query,
        timeout=timeout,
    )


def _request_with_known_session(base_url: str, path: str, *,
                                session: dict[str, Any] | None = None,
                                warnings: list[str] | None = None,
                                query: dict[str, Any] | None = None,
                                timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    session = session if isinstance(session, dict) else {}
    warnings = list(warnings or [])
    token = _safe_text(session.get("token"), "", 2000)
    header = _safe_text(session.get("header"), "X-Omni-Token", 120)
    try:
        status, data = _json_request(
            base_url,
            path,
            token=token,
            header=header,
            timeout=timeout,
            query=query,
        )
    except urllib.error.HTTPError as exc:
        body = exc.read(2000).decode("utf-8", errors="replace")
        return {
            "ok": False,
            "status": int(exc.code),
            "error": _redact(body, [token]),
            "warnings": warnings,
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": 0,
            "error": _redact(str(exc), [token]),
            "warnings": warnings,
        }
    return {
        "ok": 200 <= status < 300,
        "status": status,
        "data": _redact(data, [token]),
        "warnings": warnings,
        "session": {
            "available": bool(session),
            "header": header if session else "",
            "auth_mode": _safe_text(session.get("auth_mode"), "", 120),
            "api_base_url": _safe_text(session.get("api_base_url"), "", 1000),
            "token_present": bool(token),
        },
    }


def status(args: dict[str, Any] | None = None) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    base_url, companion, warnings = _resolve_base_url(body)
    if not base_url:
        return {
            "ok": False,
            "schema": OMNI_SCHEMA,
            "status": "unavailable",
            "companion": _safe_companion_item(companion),
            "warnings": warnings,
        }
    session, session_warnings = _session(base_url, timeout=PROBE_TIMEOUT)
    live = _request_with_known_session(
        base_url,
        "/api/live",
        session=session,
        warnings=session_warnings,
        timeout=PROBE_TIMEOUT,
    )
    status_result = _request_with_known_session(
        base_url,
        "/api/status",
        session=session,
        warnings=session_warnings,
        timeout=PROBE_TIMEOUT,
    )
    health = (companion or {}).get("health") if isinstance((companion or {}).get("health"), dict) else {}
    ready = bool(live.get("ok") or status_result.get("ok") or health.get("ok"))
    return {
        "ok": True,
        "schema": OMNI_SCHEMA,
        "status": "ready" if ready else str(health.get("status") or "unavailable"),
        "base_url": base_url,
        "companion": _safe_companion_item(companion),
        "live": live,
        "api_status": status_result,
        "warnings": warnings + list(live.get("warnings") or []) + list(status_result.get("warnings") or []),
    }


def capabilities(args: dict[str, Any] | None = None) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    base_url, companion, warnings = _resolve_base_url(body)
    if not base_url:
        return {"ok": False, "capabilities": {}, "models": [], "warnings": warnings}
    caps = _request_with_session(base_url, "/api/capabilities", timeout=DEFAULT_TIMEOUT)
    models = _request_with_session(base_url, "/v1/models", timeout=DEFAULT_TIMEOUT)
    model_items = []
    if isinstance(models.get("data"), dict):
        raw = models["data"].get("data") or models["data"].get("models") or []
        if isinstance(raw, list):
            model_items = raw[:_limit_arg(body)]
    return {
        "ok": bool(caps.get("ok") or models.get("ok")),
        "companion": _safe_companion_item(companion),
        "capabilities": caps.get("data") or {},
        "models": _redact(model_items),
        "warnings": warnings + list(caps.get("warnings") or []) + list(models.get("warnings") or []),
        "errors": [item.get("error") for item in (caps, models) if item.get("error")],
    }


def read_endpoint(path: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    base_url, companion, warnings = _resolve_base_url(body)
    if not base_url:
        return {"ok": False, "route": path, "data": {}, "warnings": warnings}
    query: dict[str, Any] = {}
    if path == "/api/outputs":
        for key in ("subdir", "kind", "limit"):
            if body.get(key) not in (None, ""):
                query[key] = body.get(key)
    result = _request_with_session(base_url, path, query=query, timeout=DEFAULT_TIMEOUT)
    data = _limited(result.get("data"), _limit_arg(body))
    return {
        "ok": bool(result.get("ok")),
        "route": path,
        "companion": _safe_companion_item(companion),
        "data": data,
        "warnings": warnings + list(result.get("warnings") or []),
        "errors": [result.get("error")] if result.get("error") else [],
    }


def workflow_run_plan(args: dict[str, Any] | None = None) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    route = "POST /api/workflows/{filename}/run" if body.get("filename") else "POST /api/workflows/run"
    workflow = body.get("workflow") if isinstance(body.get("workflow"), dict) else {}
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    return {
        "ok": bool(workflow or body.get("filename")),
        "route": route,
        "will_run": False,
        "will_generate_files": False,
        "requires_confirmation": True,
        "required_confirmations": [OMNI_PREVIEW_ROUTES[route]],
        "filename": _safe_text(body.get("filename"), "", 200),
        "workflow_node_count": len(workflow) if isinstance(workflow, dict) else 0,
        "params": copy.deepcopy(params),
        "instance_id": _safe_text(body.get("instance_id"), "", 128),
        "errors": [] if workflow or body.get("filename") else ["workflow or filename is required"],
    }


def generation_plan(kind: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    route_map = {
        "ace_step": "POST /api/ace_step/generate-ranked" if body.get("ranked") else "POST /api/ace_step/generate",
        "audio_lab": "POST /api/audio_lab/generate-ranked" if body.get("ranked") else "POST /api/audio_lab/generate",
    }
    route = route_map.get(kind, "")
    prompt = _safe_text(body.get("prompt"), "", 4000)
    status_path = "/api/ace_step/status" if kind == "ace_step" else "/api/audio_lab/status"
    status_result = read_endpoint(status_path, body)
    return {
        "ok": bool(prompt),
        "route": route,
        "kind": kind,
        "will_run": False,
        "will_generate_files": False,
        "requires_confirmation": True,
        "required_confirmations": [OMNI_PREVIEW_ROUTES.get(route, "")],
        "prompt_len": len(prompt),
        "duration_s": body.get("duration_s"),
        "ranked": bool(body.get("ranked")),
        "request": {
            key: copy.deepcopy(body.get(key))
            for key in ("prompt", "negative_prompt", "lyrics", "duration_s", "steps", "seed", "n")
            if body.get(key) not in (None, "")
        },
        "status": status_result,
        "errors": [] if prompt else ["prompt is required"],
    }


ACTION_BODY_FIELDS = {
    "worker_spawn": {"model", "device", "precision", "variant", "lora"},
    "worker_stop": set(),
    "job_cancel": set(),
    "workflow_run": {"workflow", "params", "instance_id", "client_id"},
    "workflow_run_saved": {"params", "instance_id", "client_id"},
    "ace_step_load": {"model_variant", "lm_variant", "vae_variant", "bf16", "cpu_offload", "int8", "torch_compile", "device"},
    "ace_step_unload": {"component"},
    "ace_step_generate": {"prompt", "lyrics", "negative_prompt", "duration_s", "steps", "cfg_scale", "guidance_interval", "scheduler", "seed", "bf16", "overlapped_decode", "autospawn"},
    "audio_lab_load": {"sa_variant", "vae_variant", "clap_variant", "worker_id", "device"},
    "audio_lab_unload": {"component", "worker_id"},
    "audio_lab_generate": {"prompt", "negative_prompt", "duration_s", "steps", "cfg_scale", "sigma_min", "sigma_max", "sampler", "seed", "autospawn", "worker_id"},
}


def execute_action(operation: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    op = _safe_text(operation, "", 80)
    route_info = OMNI_ACTION_ROUTES.get(op)
    if not route_info:
        return {"ok": False, "operation": op, "errors": ["unknown Omni action operation"]}
    if body.get("confirm") is not True:
        return {
            "ok": False,
            "operation": op,
            "requires_confirmation": True,
            "errors": ["confirm=true is required for Omni actions"],
        }
    # Normalize the general orchestrator aliases before GPU placement and the
    # operation-specific allowlist are applied. Otherwise a valid advertised
    # ``variant``/``model`` value is silently dropped before reaching Omni.
    if op == "audio_lab_load" and not body.get("sa_variant"):
        body = copy.deepcopy(body)
        body["sa_variant"] = body.get("variant") or body.get("model")
    elif op == "ace_step_load" and not body.get("model_variant"):
        body = copy.deepcopy(body)
        body["model_variant"] = body.get("variant") or body.get("model")
    method, path = route_info
    for key in ("worker_id", "job_id", "filename"):
        if "{" + key + "}" not in path:
            continue
        value = _safe_text(body.get(key), "", 240)
        if not value or not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            return {"ok": False, "operation": op, "errors": [f"safe {key} is required"]}
        path = path.replace("{" + key + "}", urllib.parse.quote(value, safe="._-"))

    placement = None
    if op in {"worker_spawn", "ace_step_load", "audio_lab_load"}:
        placement_args = copy.deepcopy(body)
        if op == "worker_spawn":
            placement_args["model_variant"] = body.get("variant") or body.get("model")
        placement = gpu_placement(placement_args)
        if not placement.get("ok") and not body.get("allow_unknown_vram"):
            return {
                "ok": False,
                "operation": op,
                "gpu_placement": placement,
                "errors": ["GPU placement preflight failed; model was not loaded"],
            }
        if not body.get("device") and placement.get("selected_device"):
            body = copy.deepcopy(body)
            body["device"] = placement["selected_device"].get("id")

    request_body = {
        key: copy.deepcopy(value)
        for key, value in body.items()
        if key in ACTION_BODY_FIELDS.get(op, set()) and value not in (None, "")
    }
    base_url, companion, warnings = _resolve_base_url(body)
    if not base_url:
        return {"ok": False, "operation": op, "warnings": warnings, "errors": ["Omni Studio is unavailable"]}
    session, session_warnings = _session(base_url)
    token = _safe_text(session.get("token"), "", 2000)
    header = _safe_text(session.get("header"), "X-Omni-Token", 120)
    try:
        status_code, data = _json_action_request(
            base_url, method, path, request_body, token=token, header=header, timeout=ACTION_TIMEOUT
        )
    except urllib.error.HTTPError as exc:
        error_body = exc.read(4000).decode("utf-8", errors="replace")
        return {
            "ok": False,
            "operation": op,
            "status": int(exc.code),
            "gpu_placement": placement,
            "warnings": warnings + session_warnings,
            "errors": [_redact(error_body, [token])],
        }
    except Exception as exc:
        return {
            "ok": False,
            "operation": op,
            "status": 0,
            "gpu_placement": placement,
            "warnings": warnings + session_warnings,
            "errors": [_redact(str(exc), [token])],
        }
    return {
        "ok": 200 <= status_code < 300,
        "operation": op,
        "route": f"{method} {path}",
        "status": status_code,
        "data": _redact(data, [token]),
        "gpu_placement": placement,
        "companion": _safe_companion_item(companion),
        "warnings": warnings + session_warnings,
    }
def output_import_plan(args: dict[str, Any] | None = None) -> dict[str, Any]:
    body = args if isinstance(args, dict) else {}
    raw_outputs = body.get("outputs")
    if raw_outputs is None and isinstance(body.get("output"), dict):
        raw_outputs = [body["output"]]
    if not isinstance(raw_outputs, list):
        raw_outputs = []
    trusted_root = _safe_text(body.get("trusted_output_root") or body.get("output_root"), "", 1000)
    track = body.get("track", 0)
    start_at = body.get("timeline_start", body.get("start_at", 0))
    duration = body.get("duration")
    clips: list[dict[str, Any]] = []
    media_imports: list[dict[str, Any]] = []
    warnings: list[str] = []
    errors: list[str] = []
    for idx, raw in enumerate(raw_outputs[:MAX_LIST_ITEMS]):
        if not isinstance(raw, dict):
            errors.append(f"outputs[{idx}] must be an object")
            continue
        name = _output_name(raw, f"omni_output_{idx + 1}")
        source, item_warnings = _contained_output_path(raw, trusted_root)
        warnings.extend(item_warnings)
        media_type = _safe_text(raw.get("media_type") or raw.get("type"), "", 80)
        if media_type not in {"video", "image", "audio"}:
            media_type = _guess_media_type(name)
        import_item = {
            "index": idx,
            "name": name,
            "media_type": media_type,
            "source": _redact(source),
            "requires_user_selection": not bool(source),
            "metadata": _redact({
                key: raw.get(key)
                for key in ("id", "job_id", "workflow", "prompt", "seed", "created_at", "size")
                if raw.get(key) not in (None, "")
            }),
        }
        media_imports.append(import_item)
        if not source:
            continue
        clip: dict[str, Any] = {
            "id": _safe_text(raw.get("id"), f"omni_import_{idx + 1:03d}", 80),
            "type": media_type,
            "path": source,
            "name": name,
            "track": track,
            "timeline_start": start_at,
            "generated": True,
            "source": "omni_studio",
            "omni": import_item["metadata"],
        }
        if duration not in (None, ""):
            clip["duration"] = duration
        clips.append(clip)
    return {
        "ok": bool(media_imports) and not errors,
        "route": "POST /api/project/clips/add",
        "will_register_media": False,
        "will_mutate_project": False,
        "requires_confirmation": True,
        "required_confirmations": [OMNI_PREVIEW_ROUTES["POST /api/project/clips/add"]],
        "trusted_output_root_present": bool(trusted_root),
        "media_imports": media_imports,
        "clips": clips,
        "warnings": warnings,
        "errors": errors if raw_outputs else ["provide output object or non-empty outputs array"],
    }


__all__ = [
    "OMNI_ACTION_ROUTES",
    "OMNI_PREVIEW_ROUTES",
    "OMNI_READ_ROUTES",
    "status",
    "capabilities",
    "read_endpoint",
    "workflow_run_plan",
    "generation_plan",
    "gpu_placement",
    "execute_action",
    "output_import_plan",
]
