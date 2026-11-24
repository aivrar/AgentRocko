"""Typed, guarded ComfyUI tools routed through Omni Studio.

The model-facing specialist should not need to construct arbitrary Omni URLs
or reason about authentication.  These wrappers keep the common ComfyUI
operations small while reusing the media mesh's discovery, auth, host, path,
mutation, destructive-action, and response-redaction controls.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from agent.agent_errors import CODE_BLOCKED, CODE_UPSTREAM, CODE_VALIDATION, ToolError
from agent.agent_tools import register_tool
from tools import media_mesh_tools as mesh
from tools import image_tools


_SAFE_INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")
_COMFY_DEVICE_RE = re.compile(r"^(?:cpu|cuda(?::\d+)?)$")
_INSTANCE_DEVICE_RE = re.compile(r"^comfy-(cpu|cuda\d*)-\d+$")
_SAFE_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_SAFE_WORKFLOW_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.json$")
_SAFE_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/+-]{0,159}$")
_VRAM_MODES = {"normal", "low", "none", "cpu"}
_PRECISIONS = {"", "fp16", "bf16", "fp32"}
_PREVIEW_METHODS = {"none", "auto", "latent2rgb", "taesd"}
_MODEL_CATEGORIES = {
    "checkpoints", "diffusion_models", "vae", "clip", "text_encoders",
    "loras", "controlnet", "gguf", "unet", "embeddings",
    "upscale_models", "latent_upscale_models", "clip_vision",
    "model_patches", "style_models", "audio_encoders", "diffusers",
    "configs", "gligen", "hypernetworks", "vae_approx",
    "frame_interpolation", "photomaker", "background_removal",
    "detection", "geometry_estimation", "optical_flow",
}
_PREVIEW_MAX_BYTES = 32 * 1024 * 1024
_OUTPUT_MAX_BYTES = 128 * 1024 * 1024
_OUTPUT_KINDS = {"output", "input", "temp"}
_OUTPUT_MEDIA_KINDS = {"", "image", "video", "audio", "data", "other"}
_JOB_STATUSES = {"pending", "in_progress", "completed", "failed", "cancelled"}
_JOB_SORT_FIELDS = {"created_at", "execution_duration"}


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _object(raw: str, label: str, *, allow_empty: bool = False) -> dict[str, Any]:
    text = str(raw or "").strip()
    if not text and allow_empty:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ToolError(
            CODE_VALIDATION,
            f"{label} must be valid JSON",
            {"error": str(exc)},
        ) from exc
    if not isinstance(value, dict):
        raise ToolError(CODE_VALIDATION, f"{label} must decode to an object")
    return value


def _instance_id(value: str, *, required: bool = True) -> str:
    result = str(value or "").strip()
    if not result and not required:
        return ""
    if not _SAFE_INSTANCE_ID_RE.fullmatch(result):
        raise ToolError(CODE_VALIDATION, "invalid ComfyUI instance_id")
    return result


def _client_id(value: str) -> str:
    result = str(value or "").strip()
    if result and not _SAFE_CLIENT_ID_RE.fullmatch(result):
        raise ToolError(CODE_VALIDATION, "invalid ComfyUI client_id")
    return result


def _job_id(value: str) -> str:
    result = str(value or "").strip()
    try:
        parsed = str(uuid.UUID(result))
    except (ValueError, AttributeError) as exc:
        raise ToolError(CODE_VALIDATION, "job_id must be a UUID") from exc
    if parsed != result:
        raise ToolError(
            CODE_VALIDATION,
            "job_id must be a canonical lowercase hyphenated UUID",
        )
    return result


def _job_ids(raw: str) -> list[str]:
    return [_job_id(item) for item in _string_list(raw, "job_ids_json")]


def _job_statuses(raw: str) -> list[str]:
    values = [item.lower() for item in _string_list(raw, "statuses_json")]
    invalid = sorted(set(values) - _JOB_STATUSES)
    if invalid:
        raise ToolError(
            CODE_VALIDATION,
            "statuses_json contains unsupported ComfyUI job statuses",
            {"invalid": invalid, "valid": sorted(_JOB_STATUSES)},
        )
    return values


def _workflow_filename(value: str) -> str:
    result = str(value or "").strip()
    if not _SAFE_WORKFLOW_RE.fullmatch(result):
        raise ToolError(
            CODE_VALIDATION,
            "filename must be one safe .json workflow filename",
            {"filename": result},
        )
    return result


def _template_selector(value: str, *, required: bool = False) -> str:
    result = str(value or "").strip()
    if not result and not required:
        return ""
    # ComfyUI's live default catalog includes punctuation such as parentheses,
    # ampersands, and commas.  Treat the selector as one opaque filename/id;
    # URL encoding handles punctuation while these checks retain the path
    # boundary enforced by Omni's matching endpoint.
    if (
        not result
        or len(result) > 180
        or result in {".", ".."}
        or "/" in result
        or "\\" in result
        or any(ord(char) < 32 or ord(char) == 127 for char in result)
    ):
        raise ToolError(CODE_VALIDATION, "invalid ComfyUI template selector")
    return result


def _git_ref(value: str, *, required: bool = False) -> str:
    result = str(value or "").strip()
    if not result and not required:
        return ""
    if not _SAFE_GIT_REF_RE.fullmatch(result) or result.startswith("-") or ".." in result.split("/"):
        raise ToolError(CODE_VALIDATION, "invalid ComfyUI git ref")
    return result


def _category(value: str, *, required: bool = True) -> str:
    result = str(value or "").strip().lower()
    if not result and not required:
        return ""
    if result not in _MODEL_CATEGORIES:
        raise ToolError(
            CODE_VALIDATION,
            "unsupported ComfyUI model category",
            {"valid": sorted(_MODEL_CATEGORIES)},
        )
    return result


def _query(value: str, label: str, *, min_length: int = 1, max_length: int = 160) -> str:
    result = str(value or "").strip()
    if len(result) < min_length or len(result) > max_length:
        raise ToolError(
            CODE_VALIDATION,
            f"{label} must contain {min_length}-{max_length} characters",
        )
    return result


def _string_list(raw: str, label: str) -> list[str]:
    text = str(raw or "").strip()
    if not text:
        return []
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ToolError(CODE_VALIDATION, f"{label} must be a JSON array of strings") from exc
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ToolError(CODE_VALIDATION, f"{label} must be a JSON array of strings")
    return [item.strip() for item in value if item.strip()]


def _call(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    raw = mesh.media_mesh_api_call(
        "omni",
        method,
        path,
        json.dumps(body, ensure_ascii=False) if body is not None else "",
        allow_mutation=allow_mutation,
        allow_destructive=allow_destructive,
        timeout_s=max(0.5, min(float(timeout_s or 30.0), 600.0)),
    )
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ToolError(CODE_UPSTREAM, "ComfyUI adapter returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise ToolError(CODE_UPSTREAM, "ComfyUI adapter returned a non-object result")
    return payload


def _response_data(payload: dict[str, Any]) -> Any:
    response = payload.get("response")
    if not isinstance(response, dict):
        return None
    return response.get("data")


def _multipart_field(name: str, value: str, boundary: str) -> bytes:
    return (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
        f"{value}\r\n"
    ).encode("utf-8")


def _upload_image(
    instance_id: str,
    path: str,
    filename: str,
    subfolder: str,
    overwrite: bool,
    timeout_s: float,
) -> dict[str, Any]:
    """Upload one validated local image through Omni's guarded Comfy route."""
    raw, mime, size = image_tools._read_image(path)
    safe_name = str(filename or Path(path).name).strip()
    if (
        not safe_name
        or len(safe_name) > 255
        or safe_name in {".", ".."}
        or "/" in safe_name
        or "\\" in safe_name
        or any(ord(char) < 32 or ord(char) == 127 for char in safe_name)
    ):
        raise ToolError(CODE_VALIDATION, "filename must be one safe image filename")
    expected_suffix = Path(path).suffix.lower()
    if Path(safe_name).suffix.lower() != expected_suffix:
        raise ToolError(
            CODE_VALIDATION,
            "filename extension must match the validated source image",
        )
    safe_subfolder = str(subfolder or "").strip().replace("\\", "/")
    if (
        len(safe_subfolder) > 160
        or safe_subfolder.startswith("/")
        or any(part in {"", ".", ".."} for part in safe_subfolder.split("/") if safe_subfolder)
        or any(ord(char) < 32 or ord(char) == 127 for char in safe_subfolder)
    ):
        raise ToolError(CODE_VALIDATION, "subfolder must be a safe relative path")

    boundary = "----TQComfyInput" + uuid.uuid4().hex
    chunks = [
        _multipart_field("type", "input", boundary),
        _multipart_field("overwrite", "true" if overwrite else "false", boundary),
    ]
    if safe_subfolder:
        chunks.append(_multipart_field("subfolder", safe_subfolder, boundary))
    chunks.extend([
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{safe_name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8"),
        raw,
        b"\r\n",
        f"--{boundary}--\r\n".encode("ascii"),
    ])
    body = b"".join(chunks)
    app = mesh._resolve_app("omni")
    candidates = mesh._candidate_base_urls(app, "omni")
    if not candidates:
        raise ToolError(CODE_UPSTREAM, "Omni Studio has no discoverable endpoint")
    errors: list[dict[str, Any]] = []
    route = f"/api/comfy/{instance_id}/upload/image"
    for base in candidates:
        try:
            auth, source = mesh._auth_headers(
                app, "omni", base,
                timeout_s=min(max(float(timeout_s or 60.0), 0.5), 5.0),
            )
            request = urllib.request.Request(
                base.rstrip("/") + route,
                data=body,
                headers={
                    "Accept": "application/json",
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "Content-Length": str(len(body)),
                    "User-Agent": "TQ-ComfyUI-Specialist/1",
                    **auth,
                },
                method="POST",
            )
            with urllib.request.urlopen(
                request,
                timeout=max(0.5, min(float(timeout_s or 60.0), 600.0)),
            ) as response:
                response_body = response.read(1024 * 1024 + 1)
            if len(response_body) > 1024 * 1024:
                raise ToolError(CODE_UPSTREAM, "ComfyUI upload response exceeded 1 MiB")
            payload = json.loads(response_body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ToolError(CODE_UPSTREAM, "ComfyUI upload returned a non-object result")
            return {
                "ok": True,
                "instance_id": instance_id,
                "source_path": str(Path(path)),
                "size_bytes": size,
                "mime_type": mime,
                "input": payload,
                "input_reference": "/".join(
                    part for part in (safe_subfolder, str(payload.get("name") or safe_name)) if part
                ),
                "auth_source": source,
            }
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", errors="replace")
            errors.append({"base_url": base, "status": exc.code, "detail": detail[:500]})
        except (OSError, urllib.error.URLError, TimeoutError, ValueError, ToolError) as exc:
            errors.append({"base_url": base, "error": str(exc)[:500]})
    raise ToolError(
        CODE_UPSTREAM,
        "ComfyUI input upload failed through every Omni endpoint",
        {"attempts": errors},
        retryable=True,
    )


@register_tool(
    "comfyui_status",
    "Read-only ComfyUI readiness through Omni Studio. Reports reachability, "
    "instances, saved workflows, installed model/node inventory, and optional "
    "blueprint/setup readiness. Does not start an instance or install assets.",
    category="apps",
)
def comfyui_status(
    include_inventory: bool = True,
    include_setup: bool = True,
    timeout_s: float = 3.0,
) -> str:
    """Return a compact specialist-oriented ComfyUI status packet."""
    # Probe Omni directly.  Calling media_mesh_status here used to probe every
    # companion application first, so one stopped TTS/video service could add
    # tens of seconds to an otherwise healthy ComfyUI status request.
    try:
        instances_call = _call("GET", "/api/comfy/instances", timeout_s=timeout_s)
    except ToolError as exc:
        return _json({
            "ok": False,
            "reachable": False,
            "error": exc.message,
            "details": exc.details,
            "next_action": "Start Omni Studio, then call comfyui_status again once.",
        })

    calls: dict[str, Any] = {
        "instances": instances_call,
        "workflows": _call("GET", "/api/workflows", timeout_s=timeout_s),
        "installation": _call("GET", "/api/comfy/installation/status", timeout_s=timeout_s),
    }
    if include_inventory:
        calls["models"] = _call("GET", "/api/comfy/models", timeout_s=timeout_s)
        calls["nodes"] = _call("GET", "/api/comfy/nodes", timeout_s=timeout_s)

    setup: dict[str, Any] | None = None
    if include_setup:
        try:
            setup = {
                "readiness": json.loads(mesh.media_mesh_omni_setup(
                    "readiness",
                    timeout_s=max(1.0, min(float(timeout_s or 3.0), 20.0)),
                )),
                "templates": _response_data(_call(
                    "GET",
                    "/api/assets/comfy/templates/requirements?missing_only=true",
                    timeout_s=max(1.0, min(float(timeout_s or 3.0), 30.0)),
                )),
            }
        except Exception as exc:  # readiness must remain diagnostic
            setup = {"ok": False, "error": str(exc)[:300]}

    instances_data = _response_data(calls["instances"])
    workflows_data = _response_data(calls["workflows"])
    instances = instances_data.get("instances", []) if isinstance(instances_data, dict) else []
    workflows = workflows_data.get("workflows", []) if isinstance(workflows_data, dict) else []
    return _json({
        "ok": all(bool(item.get("ok")) for item in calls.values()),
        "reachable": True,
        "instance_count": len(instances) if isinstance(instances, list) else 0,
        "ready_instances": [
            item.get("instance_id") for item in instances
            if isinstance(item, dict) and item.get("status") == "ready"
        ],
        "workflow_count": len(workflows) if isinstance(workflows, list) else 0,
        "instances": instances,
        "workflows": workflows,
        "models": _response_data(calls.get("models", {})),
        "nodes": _response_data(calls.get("nodes", {})),
        "installation": _response_data(calls.get("installation", {})),
        "setup": setup,
    })


@register_tool(
    "comfyui_instance",
    "Manage ComfyUI instances through Omni Studio with typed parameters. "
    "Actions: list, devices, models, nodes, logs, start, stop, stop_all. List reports "
    "running instances; an empty list does not block start. Start creates a new runtime "
    "with an explicit validated device (or one inferred from a canonical instance_id), "
    "optional disable_pinned_memory, and requires allow_mutation=true. Stop actions additionally require "
    "allow_destructive=true.",
    category="apps",
)
def comfyui_instance(
    action: str = "list",
    instance_id: str = "",
    device: str = "",
    vram_mode: str = "normal",
    precision: str = "",
    preview_method: str = "auto",
    disable_pinned_memory: bool = False,
    lines: int = 100,
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 30.0,
) -> str:
    requested = str(action or "list").strip().lower().replace("-", "_")
    if requested in {"list", "instances", "status"}:
        return _json(_call("GET", "/api/comfy/instances", timeout_s=timeout_s))
    if requested in {"devices", "gpus"}:
        return _json(_call("GET", "/api/devices", timeout_s=timeout_s))
    if requested == "models":
        return _json(_call("GET", "/api/comfy/models", timeout_s=timeout_s))
    if requested == "nodes":
        return _json(_call("GET", "/api/comfy/nodes", timeout_s=timeout_s))
    if requested == "logs":
        safe_id = _instance_id(instance_id)
        safe_lines = max(1, min(int(lines or 100), 2000))
        return _json(_call(
            "GET",
            f"/api/comfy/{safe_id}/logs?lines={safe_lines}",
            timeout_s=timeout_s,
        ))
    if requested == "start":
        mode = str(vram_mode or "normal").strip().lower()
        prec = str(precision or "").strip().lower()
        preview = str(preview_method or "auto").strip().lower()
        if mode not in _VRAM_MODES:
            raise ToolError(
                CODE_VALIDATION,
                "unsupported ComfyUI vram_mode",
                {"valid": sorted(_VRAM_MODES)},
            )
        if prec not in _PRECISIONS:
            raise ToolError(
                CODE_VALIDATION,
                "unsupported ComfyUI precision",
                {"valid": sorted(item for item in _PRECISIONS if item)},
            )
        if preview not in _PREVIEW_METHODS:
            raise ToolError(
                CODE_VALIDATION,
                "unsupported ComfyUI preview method",
                {"valid": sorted(_PREVIEW_METHODS)},
            )
        requested_instance = _instance_id(instance_id, required=False)
        selected_device = str(device or "").strip().lower()
        if not selected_device and requested_instance:
            match = _INSTANCE_DEVICE_RE.fullmatch(requested_instance)
            if not match:
                raise ToolError(
                    CODE_VALIDATION,
                    "cannot infer a ComfyUI device from instance_id; provide device explicitly",
                    {"instance_id": requested_instance, "examples": ["cuda:0", "cuda:1", "cpu"]},
                )
            compact = match.group(1)
            selected_device = (
                f"cuda:{compact[4:]}" if compact.startswith("cuda") and compact[4:]
                else compact
            )
        if selected_device and not _COMFY_DEVICE_RE.fullmatch(selected_device):
            raise ToolError(
                CODE_VALIDATION,
                "invalid ComfyUI device; use cpu, cuda, or cuda:<index>",
                {"device": selected_device},
            )
        body: dict[str, Any] = {
            "vram_mode": mode,
            "preview_method": preview,
            "disable_pinned_memory": bool(disable_pinned_memory),
        }
        if selected_device:
            body["device"] = selected_device
        if prec:
            body["precision"] = prec
        return _json(_call(
            "POST",
            "/api/comfy/start",
            body,
            allow_mutation=allow_mutation,
            timeout_s=timeout_s,
        ))
    if requested == "stop":
        safe_id = _instance_id(instance_id)
        return _json(_call(
            "POST",
            f"/api/comfy/{safe_id}/stop",
            {},
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))
    if requested in {"stop_all", "stopall"}:
        return _json(_call(
            "POST",
            "/api/comfy/stop-all",
            {},
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))
    raise ToolError(
        CODE_VALIDATION,
        "unknown ComfyUI instance action",
        {"valid": ["list", "devices", "models", "nodes", "logs", "start", "stop", "stop_all"]},
    )


@register_tool(
    "comfyui_discovery",
    "Dynamically inspect current bundled/user ComfyUI templates, resolve their "
    "model requirements, search installed/Manager/Hugging Face models, search "
    "extension packages and their provided nodes, and inspect exact live node "
    "schemas before use. Read actions: templates, search_models, inspect_model_repo, "
    "search_manager_models, search_installed_models, search_extensions, "
    "search_live_nodes (one query or an exact queries_json batch), inspect_node, installed. Mutation actions include "
    "install_templates, install_model, install_url, install_manager_model, and "
    "install_extension. Extension installs use ComfyUI-Manager's guarded lifecycle.",
    category="apps",
)
def comfyui_discovery(
    action: str = "templates",
    query: str = "",
    queries_json: str = "",
    category: str = "",
    filename: str = "",
    repo: str = "",
    file: str = "",
    name: str = "",
    url: str = "",
    repo_url: str = "",
    ref: str = "",
    base: str = "",
    save_path: str = "",
    instance_id: str = "",
    categories_json: str = "",
    templates_json: str = "",
    missing_only: bool = True,
    summary_only: bool | None = None,
    include_templates: bool = False,
    exact: bool = False,
    include_schema: bool = False,
    dry_run: bool = True,
    auto_restart: bool = True,
    refresh: bool = False,
    repo_limit: int = 8,
    limit: int = 50,
    allow_mutation: bool = False,
    timeout_s: float = 120.0,
) -> str:
    requested = str(action or "templates").strip().lower().replace("-", "_")
    if requested == "search":
        raise ToolError(
            CODE_VALIDATION,
            "comfyui_discovery has no ambiguous generic search; choose the exact catalog",
            {
                "valid_search_actions": [
                    "search_installed_models",
                    "search_manager_models",
                    "search_models",
                    "search_extensions",
                    "search_live_nodes",
                ],
                "workflow_search": "Use comfyui_workflow(action='search').",
            },
        )
    if requested in {"templates", "requirements", "template_requirements"}:
        effective_summary = (
            requested == "templates" if summary_only is None else bool(summary_only)
        )
        params: dict[str, Any] = {
            "missing_only": "true" if missing_only else "false",
            "summary_only": "true" if effective_summary else "false",
            "include_templates": "true" if include_templates else "false",
        }
        selector = _template_selector(filename)
        if selector:
            params["filename"] = selector
        return _json(_call(
            "GET",
            "/api/assets/comfy/templates/requirements?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested in {"installed", "inventory", "models"}:
        return _json(_call("GET", "/api/assets/comfy", timeout_s=timeout_s))
    if requested in {"search_models", "model_search", "search_huggingface_models"}:
        params = {
            "q": _query(query, "query", min_length=2),
            "repo_limit": max(1, min(int(repo_limit or 8), 20)),
            "file_limit": max(1, min(int(limit or 50), 100)),
        }
        safe_category = _category(category, required=False)
        if safe_category:
            params["category"] = safe_category
        return _json(_call(
            "GET",
            "/api/registry/comfy/models/search?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested in {"inspect_model_repo", "inspect_repository", "list_repo_models"}:
        safe_repo = str(repo or "").strip()
        if not _SAFE_REPO_RE.fullmatch(safe_repo):
            raise ToolError(CODE_VALIDATION, "repo must be a safe Hugging Face org/name")
        params = {
            "repo": safe_repo,
            "file_limit": max(1, min(int(limit or 100), 500)),
        }
        safe_category = _category(category, required=False)
        if safe_category:
            params["category"] = safe_category
        return _json(_call(
            "GET",
            "/api/registry/comfy/models/repository?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested in {"search_nodes", "node_search", "search_extensions", "extension_search"}:
        params = {
            "q": str(query or "").strip(),
            "limit": max(1, min(int(limit or 50), 500)),
            "refresh": "true" if refresh else "false",
        }
        return _json(_call(
            "GET",
            "/api/registry/comfy/nodes/search?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested in {"search_live_nodes", "live_nodes", "inspect_node"}:
        safe_instance = _instance_id(instance_id)
        queries = _string_list(queries_json, "queries_json")
        if len(queries) > 24:
            raise ToolError(
                CODE_VALIDATION,
                "queries_json may contain at most 24 live node names",
            )
        if queries:
            deduped: list[str] = []
            seen_queries: set[str] = set()
            for item in queries:
                safe_query = _query(item, "queries_json item")
                folded = safe_query.casefold()
                if folded not in seen_queries:
                    seen_queries.add(folded)
                    deduped.append(safe_query)
            combined: list[dict[str, Any]] = []
            seen_classes: set[str] = set()
            lookups: list[dict[str, Any]] = []
            for item in deduped:
                params = {
                    "q": item,
                    "exact": "true" if exact else "false",
                    "include_schema": "true" if include_schema else "false",
                    "limit": max(1, min(int(limit or 50), 200)),
                }
                payload = _call(
                    "GET",
                    f"/api/comfy/{safe_instance}/nodes/search?"
                    + urllib.parse.urlencode(params),
                    timeout_s=timeout_s,
                )
                data = _response_data(payload)
                rows = data.get("nodes") if isinstance(data, dict) else []
                if not isinstance(rows, list):
                    rows = []
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    class_type = str(row.get("class_type") or "").strip()
                    identity = class_type.casefold() if class_type else json.dumps(
                        row, ensure_ascii=False, sort_keys=True,
                    )
                    if identity in seen_classes:
                        continue
                    seen_classes.add(identity)
                    combined.append(row)
                lookups.append({
                    "query": item,
                    "total": int(data.get("total") or len(rows))
                    if isinstance(data, dict) else len(rows),
                })
            return _json({
                "ok": True,
                "action": "search_live_nodes",
                "instance_id": safe_instance,
                "exact": bool(exact),
                "include_schema": bool(include_schema),
                "queries": deduped,
                "lookups": lookups,
                "nodes": combined,
                "total": len(combined),
            })
        params = {
            "q": _query(query, "query"),
            "exact": "true" if requested == "inspect_node" or exact else "false",
            "include_schema": "true" if requested == "inspect_node" or include_schema else "false",
            "limit": max(1, min(int(limit or 50), 200)),
        }
        return _json(_call(
            "GET",
            f"/api/comfy/{safe_instance}/nodes/search?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested in {"search_manager_models", "manager_model_search"}:
        params: dict[str, Any] = {
            "q": str(query or "").strip(),
            "limit": max(1, min(int(limit or 50), 500)),
        }
        safe_category = _category(category, required=False)
        if safe_category:
            params["category"] = safe_category
        return _json(_call(
            "GET",
            "/api/registry/comfy/manager-models/search?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested in {"search_installed_models", "installed_model_search"}:
        params = {
            "q": str(query or "").strip(),
            "limit": max(1, min(int(limit or 100), 1000)),
        }
        safe_category = _category(category, required=False)
        if safe_category:
            params["category"] = safe_category
        return _json(_call(
            "GET",
            "/api/registry/comfy/installed-models/search?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested in {"install_manager_model", "download_manager_model"}:
        body = {
            "name": _query(name, "name", max_length=240),
            "filename": _query(filename, "filename", max_length=255),
            "base": _query(base, "base", max_length=160),
            "save_path": _category(save_path),
            "dry_run": bool(dry_run),
            "timeout_s": max(60, min(int(timeout_s or 1800), 7200)),
        }
        safe_instance = _instance_id(instance_id, required=False)
        if safe_instance:
            body["instance_id"] = safe_instance
        return _json(_call(
            "POST",
            "/api/comfy/models/manager/install",
            body,
            allow_mutation=bool(allow_mutation or dry_run),
            timeout_s=timeout_s,
        ))
    if requested in {"install_templates", "install_template_assets"}:
        selected_filename = _template_selector(filename) or None
        selected_templates = _string_list(templates_json, "templates_json")
        if not selected_filename and not selected_templates:
            raise ToolError(
                CODE_VALIDATION,
                "install_templates requires filename or a non-empty templates_json; broad catalog installs are disabled",
            )
        body = {
            "filename": selected_filename,
            "missing_only": bool(missing_only),
            "limit": max(1, min(int(limit or 50), 2000)),
            "categories": _string_list(categories_json, "categories_json"),
            "templates": selected_templates,
            "dry_run": bool(dry_run),
        }
        for item in body["categories"]:
            _category(item)
        return _json(_call(
            "POST",
            "/api/assets/comfy/templates/install",
            body,
            # A dry-run is read-only at the server even though it uses POST.
            # Let the transport pass it without granting real mutation.
            allow_mutation=bool(allow_mutation or dry_run),
            timeout_s=timeout_s,
        ))
    if requested in {"install_model", "download_model"}:
        safe_category = _category(category)
        safe_repo = str(repo or "").strip()
        if not _SAFE_REPO_RE.fullmatch(safe_repo):
            raise ToolError(CODE_VALIDATION, "repo must be a safe Hugging Face org/name")
        body = {"repo": safe_repo}
        if str(file or "").strip():
            body["file"] = str(file).strip()
        if str(name or "").strip():
            body["name"] = str(name).strip()
        return _json(_call(
            "POST",
            f"/api/assets/comfy/{safe_category}/install",
            body,
            allow_mutation=allow_mutation,
            timeout_s=timeout_s,
        ))
    if requested in {"install_url", "download_url"}:
        safe_category = _category(category)
        safe_url = str(url or "").strip()
        parsed = urllib.parse.urlsplit(safe_url)
        if parsed.scheme != "https" or parsed.netloc.lower() != "huggingface.co":
            raise ToolError(CODE_VALIDATION, "url must be an HTTPS Hugging Face asset URL")
        body = {"url": safe_url}
        if str(name or "").strip():
            body["name"] = str(name).strip()
        return _json(_call(
            "POST",
            f"/api/assets/comfy/{safe_category}/install-url",
            body,
            allow_mutation=allow_mutation,
            timeout_s=timeout_s,
        ))
    if requested in {"install_node", "download_node", "install_extension"}:
        safe_repo_url = str(repo_url or "").strip()
        if not safe_repo_url:
            raise ToolError(CODE_VALIDATION, "repo_url is required")
        if str(ref or "").strip():
            raise ToolError(
                CODE_VALIDATION,
                "Manager lifecycle installs select the registry version; ref is not supported",
            )
        body = {
            "action": "install",
            "repo_url": safe_repo_url,
            "dry_run": bool(dry_run),
            "auto_restart": bool(auto_restart),
        }
        safe_instance = _instance_id(instance_id, required=False)
        if safe_instance:
            body["instance_id"] = safe_instance
        return _json(_call(
            "POST",
            "/api/comfy/extensions/manage",
            body,
            allow_mutation=bool(allow_mutation or dry_run),
            timeout_s=timeout_s,
        ))
    raise ToolError(CODE_VALIDATION, "unknown ComfyUI discovery action", {
        "valid": [
            "templates", "installed", "search_models", "inspect_model_repo", "search_manager_models",
            "search_installed_models", "search_extensions", "search_live_nodes",
            "inspect_node", "install_templates", "install_model", "install_url",
            "install_manager_model", "install_extension",
        ],
    })


@register_tool(
    "comfyui_maintenance",
    "Inspect, plan, update, and monitor the managed ComfyUI installation. "
    "Actions: status, check_update, update, extension_status, extension_update, "
    "extensions_update_all, extension_enable, extension_disable, "
    "extension_reinstall, extension_fix, extension_uninstall, jobs, "
    "extension_jobs, job, cancel_job. Extension actions bundle Manager "
    "preflight, snapshot, bounded execution, restart, verification, and recovery.",
    category="apps",
)
def comfyui_maintenance(
    action: str = "status",
    ref: str = "",
    job_id: str = "",
    instance_id: str = "",
    node: str = "",
    repo_url: str = "",
    dry_run: bool = True,
    auto_restart: bool = True,
    limit: int = 50,
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 120.0,
) -> str:
    requested = str(action or "status").strip().lower().replace("-", "_")
    safe_ref = _git_ref(ref)
    if requested in {"status", "installation_status", "check_update", "plan_update"}:
        params: dict[str, str] = {
            "check_remote": "true" if requested in {"check_update", "plan_update"} else "false",
        }
        if safe_ref:
            params["ref"] = safe_ref
        elif requested in {"check_update", "plan_update"}:
            params["ref"] = "latest"
        return _json(_call(
            "GET",
            "/api/comfy/installation/status?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested == "update":
        if not safe_ref:
            raise ToolError(
                CODE_VALIDATION,
                "update requires an explicit ref; use ref='latest' for origin HEAD",
            )
        body: dict[str, Any] = {"dry_run": False}
        body["ref"] = safe_ref
        return _json(_call(
            "POST",
            "/api/comfy/installation/update",
            body,
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))
    if requested in {"extension_status", "extensions", "extension_inventory"}:
        params = {}
        safe_instance = _instance_id(instance_id, required=False)
        if safe_instance:
            params["instance_id"] = safe_instance
        return _json(_call(
            "GET",
            "/api/comfy/extensions/status"
            + ("?" + urllib.parse.urlencode(params) if params else ""),
            timeout_s=timeout_s,
        ))
    extension_actions = {
        "extension_update": "update",
        "extensions_update_all": "update_all",
        "extension_enable": "enable",
        "extension_disable": "disable",
        "extension_reinstall": "reinstall",
        "extension_fix": "fix",
        "extension_uninstall": "uninstall",
    }
    if requested in extension_actions:
        operation = extension_actions[requested]
        safe_instance = _instance_id(instance_id, required=False)
        body: dict[str, Any] = {
            "action": operation,
            "dry_run": bool(dry_run),
            "auto_restart": bool(auto_restart),
            "timeout_s": max(30, min(int(timeout_s), 1800)),
        }
        if safe_instance:
            body["instance_id"] = safe_instance
        if operation != "update_all":
            safe_node = str(node or "").strip()
            if not safe_node:
                raise ToolError(CODE_VALIDATION, "node is required for this extension action")
            body["node"] = safe_node
        if str(repo_url or "").strip():
            body["repo_url"] = str(repo_url).strip()
        destructive = operation in {"update", "update_all", "reinstall", "fix", "uninstall"}
        return _json(_call(
            "POST",
            "/api/comfy/extensions/manage",
            body,
            allow_mutation=bool(allow_mutation or dry_run),
            allow_destructive=bool(allow_destructive or (dry_run and destructive)),
            timeout_s=timeout_s,
        ))
    if requested in {"jobs", "list_jobs", "extension_jobs"}:
        query_string = urllib.parse.urlencode({
            "kind": "comfy_extension" if requested == "extension_jobs" else "comfy_update",
            "limit": max(1, min(int(limit or 50), 1000)),
        })
        return _json(_call("GET", f"/api/jobs?{query_string}", timeout_s=timeout_s))
    safe_job = _query(job_id, "job_id", min_length=1, max_length=96)
    encoded_job = urllib.parse.quote(safe_job, safe="")
    if requested in {"job", "job_status"}:
        return _json(_call("GET", f"/api/jobs/{encoded_job}", timeout_s=timeout_s))
    if requested in {"cancel_job", "cancel"}:
        return _json(_call(
            "POST",
            f"/api/jobs/{encoded_job}/cancel",
            {},
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))
    raise ToolError(CODE_VALIDATION, "unknown ComfyUI maintenance action", {
        "valid": [
            "status", "check_update", "update", "extension_status",
            "extension_update", "extensions_update_all", "extension_enable",
            "extension_disable", "extension_reinstall", "extension_fix",
            "extension_uninstall", "jobs", "extension_jobs", "job", "cancel_job",
        ],
    })


@register_tool(
    "comfyui_workflow",
    "Search, tag, inspect, save, run, queue, or delete ComfyUI workflows and "
    "live templates through Omni Studio. Search matches filenames, tags, "
    "descriptions, node classes/titles, and readable content including Note "
    "nodes. Results label local versus remote-API templates. Actions: list, "
    "search, get, get_template, metadata, run_saved, run_inline, queue, "
    "save, delete. Mutations require allow_mutation=true; delete also requires "
    "allow_destructive=true.",
    category="apps",
)
def comfyui_workflow(
    action: str = "list",
    filename: str = "",
    workflow_json: str = "",
    params_json: str = "",
    instance_id: str = "",
    client_id: str = "",
    query: str = "",
    tags_json: str = "",
    description: str = "",
    scope: str = "all",
    source: str = "",
    package: str = "",
    limit: int = 50,
    overwrite: bool = False,
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 600.0,
) -> str:
    requested = str(action or "list").strip().lower().replace("-", "_")
    if requested in {"list", "workflows"}:
        return _json(_call("GET", "/api/workflows", timeout_s=timeout_s))
    if requested in {"search", "search_workflows", "search_templates"}:
        safe_scope = str(scope or "all").strip().lower()
        if requested == "search_templates":
            safe_scope = "templates"
        if safe_scope not in {"all", "saved", "templates"}:
            raise ToolError(CODE_VALIDATION, "scope must be all, saved, or templates")
        tags = _string_list(tags_json, "tags_json")
        clean_query = str(query or "").strip()
        if not clean_query and not tags:
            raise ToolError(CODE_VALIDATION, "query or tags_json is required")
        params = {
            "q": clean_query,
            "tags": ",".join(tags),
            "scope": safe_scope,
            "limit": max(1, min(int(limit or 50), 200)),
        }
        return _json(_call(
            "GET",
            "/api/workflows/search?" + urllib.parse.urlencode(params),
            timeout_s=timeout_s,
        ))
    if requested in {"get", "inspect"}:
        name = _workflow_filename(filename)
        return _json(_call("GET", f"/api/workflows/{name}", timeout_s=timeout_s))
    if requested in {"get_template", "inspect_template"}:
        selector = _template_selector(filename, required=True)
        params = {}
        clean_source = str(source or "").strip()
        clean_package = str(package or "").strip()
        if clean_source:
            params["source"] = _query(clean_source, "source", max_length=80)
        if clean_package:
            params["package"] = _query(clean_package, "package", max_length=200)
        suffix = "?" + urllib.parse.urlencode(params) if params else ""
        template_id = selector[:-5] if selector.lower().endswith(".json") else selector
        return _json(_call(
            "GET",
            f"/api/workflow-templates/{urllib.parse.quote(template_id)}{suffix}",
            timeout_s=timeout_s,
        ))
    if requested in {"metadata", "tag", "set_metadata"}:
        name = _workflow_filename(filename)
        return _json(_call(
            "PUT",
            f"/api/workflows/{name}/metadata",
            {
                "tags": _string_list(tags_json, "tags_json"),
                "description": str(description or "").strip(),
            },
            allow_mutation=allow_mutation,
            timeout_s=timeout_s,
        ))

    safe_instance = _instance_id(instance_id, required=False)
    safe_client = _client_id(client_id)
    if requested in {"run_saved", "run", "parameterized"}:
        name = _workflow_filename(filename)
        body: dict[str, Any] = {"params": _object(params_json, "params_json", allow_empty=True)}
        if safe_instance:
            body["instance_id"] = safe_instance
        if safe_client:
            body["client_id"] = safe_client
        return _json(_call(
            "POST",
            f"/api/workflows/{name}/run",
            body,
            allow_mutation=allow_mutation,
            timeout_s=timeout_s,
        ))
    if requested == "run_inline":
        body = {"workflow": _object(workflow_json, "workflow_json")}
        if safe_instance:
            body["instance_id"] = safe_instance
        if safe_client:
            body["client_id"] = safe_client
        return _json(_call(
            "POST",
            "/api/workflows/run",
            body,
            allow_mutation=allow_mutation,
            timeout_s=timeout_s,
        ))
    if requested == "queue":
        name = _workflow_filename(filename)
        query: dict[str, str] = {}
        if safe_instance:
            query["instance_id"] = safe_instance
        if safe_client:
            query["client_id"] = safe_client
        suffix = "?" + urllib.parse.urlencode(query) if query else ""
        return _json(_call(
            "POST",
            f"/api/workflows/{name}/queue{suffix}",
            {},
            allow_mutation=allow_mutation,
            timeout_s=timeout_s,
        ))
    if requested == "save":
        name = _workflow_filename(filename)
        body = {
            "workflow": _object(workflow_json, "workflow_json"),
            "overwrite": bool(overwrite),
        }
        tags = _string_list(tags_json, "tags_json")
        clean_description = str(description or "").strip()
        if tags or clean_description:
            body["tags"] = tags
            body["description"] = clean_description
        return _json(_call(
            "PUT",
            f"/api/workflows/{name}",
            body,
            allow_mutation=allow_mutation,
            timeout_s=timeout_s,
        ))
    if requested == "delete":
        name = _workflow_filename(filename)
        return _json(_call(
            "DELETE",
            f"/api/workflows/{name}",
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))
    raise ToolError(
        CODE_VALIDATION,
        "unknown ComfyUI workflow action",
        {"valid": [
            "list", "search", "get", "get_template", "metadata", "run_saved", "run_inline",
            "queue", "save", "delete",
        ]},
    )


@register_tool(
    "comfyui_input",
    "Stage one validated local image into a ready ComfyUI instance through "
    "Omni Studio. The returned input_reference is the value to place in a "
    "LoadImage node. Upload requires allow_mutation=true; overwrite also "
    "requires allow_destructive=true.",
    category="apps",
)
def comfyui_input(
    instance_id: str,
    path: str,
    filename: str = "",
    subfolder: str = "",
    overwrite: bool = False,
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 60.0,
) -> str:
    safe_id = _instance_id(instance_id)
    if not allow_mutation:
        raise ToolError(
            CODE_BLOCKED,
            "ComfyUI input upload requires allow_mutation=true",
        )
    if overwrite and not allow_destructive:
        raise ToolError(
            CODE_BLOCKED,
            "overwriting an existing ComfyUI input requires allow_destructive=true",
        )
    return _json(_upload_image(
        safe_id,
        path,
        filename,
        subfolder,
        bool(overwrite),
        timeout_s,
    ))


@register_tool(
    "comfyui_execution",
    "Inspect and control native ComfyUI execution jobs through one ready Omni "
    "instance. Read actions: jobs, job, wait_job, queue, history. wait_job "
    "performs bounded internal polling so agents do not repeat identical status "
    "calls. Guarded mutation "
    "actions: cancel_job, cancel_jobs, cancel_all, clear_pending, interrupt_all, "
    "clear_history, delete_history, unload_models. cancel_all affects the "
    "running and pending jobs visible in one live snapshot; clear_pending never "
    "interrupts the running job.",
    category="apps",
)
def comfyui_execution(
    action: str = "jobs",
    instance_id: str = "",
    job_id: str = "",
    job_ids_json: str = "",
    statuses_json: str = "",
    workflow_id: str = "",
    sort_by: str = "created_at",
    sort_order: str = "desc",
    limit: int = 50,
    offset: int = 0,
    poll_interval_s: float = 2.0,
    unload_models: bool = True,
    free_memory: bool = True,
    allow_mutation: bool = False,
    allow_destructive: bool = False,
    timeout_s: float = 30.0,
) -> str:
    """Use ComfyUI's native job/queue/history/memory APIs via Omni's proxy."""
    requested = str(action or "jobs").strip().lower().replace("-", "_")
    safe_instance = _instance_id(instance_id)
    proxy = f"/api/comfy/{safe_instance}/proxy"
    bounded_limit = max(1, min(int(limit or 50), 1000))
    bounded_offset = max(0, int(offset or 0))
    destructive_actions = {
        "cancel_job", "cancel", "cancel_jobs", "cancel_batch", "cancel_all",
        "cancel_queue", "clear_pending", "interrupt_all", "interrupt",
        "clear_history", "delete_history", "unload_models", "free",
    }
    if requested in destructive_actions and not allow_destructive:
        raise ToolError(
            CODE_BLOCKED,
            "ComfyUI cancellation, clearing, interruption, and model unloading "
            "require allow_destructive=true",
            {"action": requested},
        )

    if requested in {"jobs", "list_jobs"}:
        statuses = _job_statuses(statuses_json)
        safe_sort = str(sort_by or "created_at").strip().lower()
        safe_order = str(sort_order or "desc").strip().lower()
        if safe_sort not in _JOB_SORT_FIELDS:
            raise ToolError(
                CODE_VALIDATION,
                "unsupported ComfyUI job sort field",
                {"valid": sorted(_JOB_SORT_FIELDS)},
            )
        if safe_order not in {"asc", "desc"}:
            raise ToolError(CODE_VALIDATION, "sort_order must be asc or desc")
        query: dict[str, Any] = {
            "sort_by": safe_sort,
            "sort_order": safe_order,
            "limit": bounded_limit,
            "offset": bounded_offset,
        }
        if statuses:
            query["status"] = ",".join(statuses)
        if str(workflow_id or "").strip():
            query["workflow_id"] = _query(
                workflow_id, "workflow_id", min_length=1, max_length=160,
            )
        return _json(_call(
            "GET",
            f"{proxy}/api/jobs?{urllib.parse.urlencode(query)}",
            timeout_s=timeout_s,
        ))

    if requested in {"job", "get_job"}:
        safe_job = _job_id(job_id)
        return _json(_call(
            "GET", f"{proxy}/api/jobs/{safe_job}", timeout_s=timeout_s,
        ))

    if requested in {"wait_job", "wait", "await_job"}:
        safe_job = _job_id(job_id)
        overall_timeout = max(1.0, min(float(timeout_s or 30.0), 600.0))
        poll_interval = max(0.5, min(float(poll_interval_s or 2.0), 10.0))
        deadline = time.monotonic() + overall_timeout
        polls = 0
        last_call: dict[str, Any] | None = None
        last_data: Any = None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 and polls:
                return _json({
                    "ok": bool(last_call and last_call.get("ok")),
                    "action": "wait_job",
                    "job_id": safe_job,
                    "terminal": False,
                    "timed_out": True,
                    "polls": polls,
                    "elapsed_seconds": round(overall_timeout, 3),
                    "job": last_data,
                    "response": last_call,
                })
            per_call_timeout = max(
                0.5, min(15.0, remaining if remaining > 0 else 0.5),
            )
            last_call = _call(
                "GET", f"{proxy}/api/jobs/{safe_job}",
                timeout_s=per_call_timeout,
            )
            polls += 1
            last_data = _response_data(last_call)
            response = last_call.get("response") if isinstance(last_call.get("response"), dict) else {}
            upstream_status = int(response.get("status") or 0)
            if not last_call.get("ok") and upstream_status in {404, 503}:
                # Native Comfy job records are process-local. If its instance
                # exits, continuing to poll can never recover the job and used
                # to leave TQ reporting in_progress until every outer timeout.
                return _json({
                    "ok": False,
                    "action": "wait_job",
                    "job_id": safe_job,
                    "terminal": True,
                    "timed_out": False,
                    "status": "failed",
                    "polls": polls,
                    "elapsed_seconds": round(
                        overall_timeout - max(0.0, deadline - time.monotonic()), 3,
                    ),
                    "error": "ComfyUI instance became unavailable while the job was active",
                    "job": last_data,
                    "response": last_call,
                })
            job = last_data.get("job") if isinstance(last_data, dict) else None
            if not isinstance(job, dict):
                job = last_data if isinstance(last_data, dict) else {}
            status = str(job.get("status") or "").strip().lower()
            if status in {"completed", "failed", "cancelled"}:
                elapsed = overall_timeout - max(0.0, deadline - time.monotonic())
                return _json({
                    "ok": bool(last_call.get("ok")),
                    "action": "wait_job",
                    "job_id": safe_job,
                    "terminal": True,
                    "timed_out": False,
                    "status": status,
                    "polls": polls,
                    "elapsed_seconds": round(elapsed, 3),
                    "job": last_data,
                    "response": last_call,
                })
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(poll_interval, remaining))

    if requested in {"queue", "get_queue"}:
        return _json(_call("GET", f"{proxy}/queue", timeout_s=timeout_s))

    if requested in {"history", "get_history"}:
        if str(job_id or "").strip():
            safe_job = _job_id(job_id)
            path = f"{proxy}/history/{safe_job}"
        else:
            path = f"{proxy}/history?" + urllib.parse.urlencode({
                "max_items": bounded_limit,
                "offset": bounded_offset,
            })
        return _json(_call("GET", path, timeout_s=timeout_s))

    if requested in {"cancel_job", "cancel"}:
        safe_job = _job_id(job_id)
        return _json(_call(
            "POST",
            f"{proxy}/api/jobs/{safe_job}/cancel",
            {},
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))

    if requested in {"cancel_jobs", "cancel_batch"}:
        ids = _job_ids(job_ids_json)
        if not ids:
            raise ToolError(CODE_VALIDATION, "job_ids_json must contain at least one UUID")
        return _json(_call(
            "POST",
            f"{proxy}/api/jobs/cancel",
            {"job_ids": ids},
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))

    if requested in {"cancel_all", "cancel_queue"}:
        snapshot_call = _call(
            "GET",
            f"{proxy}/api/jobs?status=pending%2Cin_progress&sort_by=created_at&sort_order=asc",
            timeout_s=timeout_s,
        )
        snapshot = _response_data(snapshot_call)
        jobs = snapshot.get("jobs", []) if isinstance(snapshot, dict) else []
        ids = [
            str(item.get("id")) for item in jobs
            if isinstance(item, dict) and item.get("id")
        ]
        for item in ids:
            _job_id(item)
        cancel_call = _call(
            "POST",
            f"{proxy}/api/jobs/cancel",
            {"job_ids": ids},
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        )
        after_call = _call("GET", f"{proxy}/queue", timeout_s=timeout_s)
        after = _response_data(after_call)
        return _json({
            "ok": bool(cancel_call.get("ok")),
            "action": "cancel_all",
            "snapshot_job_ids": ids,
            "snapshot_count": len(ids),
            "cancel": cancel_call,
            "queue_after": after,
        })

    if requested == "clear_pending":
        clear_call = _call(
            "POST",
            f"{proxy}/queue",
            {"clear": True},
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        )
        after_call = _call("GET", f"{proxy}/queue", timeout_s=timeout_s)
        return _json({
            "ok": bool(clear_call.get("ok")),
            "action": "clear_pending",
            "clear": clear_call,
            "queue_after": _response_data(after_call),
        })

    if requested in {"interrupt_all", "interrupt"}:
        return _json(_call(
            "POST",
            f"{proxy}/interrupt",
            {},
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))

    if requested in {"clear_history", "delete_history"}:
        if requested == "clear_history":
            body = {"clear": True}
        else:
            ids = _job_ids(job_ids_json)
            if not ids:
                raise ToolError(CODE_VALIDATION, "job_ids_json must contain at least one UUID")
            body = {"delete": ids}
        return _json(_call(
            "POST",
            f"{proxy}/history",
            body,
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        ))

    if requested in {"unload_models", "free"}:
        if not unload_models and not free_memory:
            raise ToolError(
                CODE_VALIDATION,
                "unload_models or free_memory must be true",
            )
        call = _call(
            "POST",
            f"{proxy}/free",
            {
                "unload_models": bool(unload_models),
                "free_memory": bool(free_memory),
            },
            allow_mutation=allow_mutation,
            allow_destructive=allow_destructive,
            timeout_s=timeout_s,
        )
        return _json({
            "ok": bool(call.get("ok")),
            "action": "unload_models",
            "requested": {
                "unload_models": bool(unload_models),
                "free_memory": bool(free_memory),
            },
            "acknowledged": bool(call.get("ok")),
            "note": "ComfyUI applies the memory flags on its prompt-worker loop.",
            "response": call,
        })

    raise ToolError(CODE_VALIDATION, "unknown ComfyUI execution action", {
        "valid": [
            "jobs", "job", "wait_job", "queue", "history", "cancel_job", "cancel_jobs",
            "cancel_all", "clear_pending", "interrupt_all", "clear_history",
            "delete_history", "unload_models",
        ],
    })


def _preview_target(instance_id: str, mime: str) -> Path:
    extension = {"image/jpeg": ".jpg", "image/png": ".png"}.get(mime, ".bin")
    root = Path(__file__).resolve().parents[1] / ".codex_tmp" / "comfyui_previews"
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    return root / f"{instance_id}_{stamp}_{time.time_ns() % 1_000_000:06d}{extension}"


def _output_relpath(value: str) -> str:
    result = str(value or "").strip().replace("\\", "/")
    if not result or len(result) > 512 or "\x00" in result:
        raise ToolError(CODE_VALIDATION, "invalid ComfyUI output path")
    if any(segment in {"", ".", ".."} for segment in result.split("/")):
        raise ToolError(CODE_VALIDATION, "invalid ComfyUI output path")
    return result


def _output_target(relpath: str, mime: str) -> Path:
    extensions = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "audio/wav": ".wav",
        "audio/mpeg": ".mp3",
        "audio/ogg": ".ogg",
    }
    suffix = extensions.get(mime) or Path(relpath).suffix.lower() or ".bin"
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(relpath).stem)[:80] or "output"
    root = Path(__file__).resolve().parents[1] / ".codex_tmp" / "comfyui_outputs"
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    return root / f"{stem}_{stamp}_{time.time_ns() % 1_000_000:06d}{suffix}"


def _capture_output(relpath: str, kind: str, thumb_width: int, timeout_s: float) -> dict[str, Any]:
    app = mesh._resolve_app("omni")
    candidates = mesh._candidate_base_urls(app, "omni")
    if not candidates:
        raise ToolError(CODE_UPSTREAM, "Omni Studio has no discoverable endpoint")
    query: dict[str, Any] = {"kind": kind}
    if thumb_width:
        query.update({"thumb": 1, "w": thumb_width})
    path = (
        f"/api/outputs/{urllib.parse.quote(relpath, safe='/')}?"
        + urllib.parse.urlencode(query)
    )
    errors: list[dict[str, Any]] = []
    for base in candidates:
        try:
            auth, source = mesh._auth_headers(
                app,
                "omni",
                base,
                timeout_s=min(max(float(timeout_s or 30.0), 0.5), 5.0),
            )
            req = urllib.request.Request(
                base.rstrip("/") + path,
                headers={"Accept": "image/*,video/*,audio/*", "User-Agent": "TQ-ComfyUI-Specialist/1", **auth},
                method="GET",
            )
            with urllib.request.urlopen(
                req,
                timeout=max(0.5, min(float(timeout_s or 30.0), 600.0)),
            ) as response:
                mime = str(response.headers.get("Content-Type") or "").split(";", 1)[0].lower()
                if not mime.startswith(("image/", "video/", "audio/")):
                    raise ToolError(
                        CODE_UPSTREAM,
                        "ComfyUI output is not Canvas-compatible media",
                        {"content_type": mime},
                    )
                body = response.read(_OUTPUT_MAX_BYTES + 1)
            if len(body) > _OUTPUT_MAX_BYTES:
                raise ToolError(CODE_UPSTREAM, "ComfyUI output exceeds the 128 MiB capture limit")
            target = _output_target(relpath, mime)
            target.write_bytes(body)
            mesh._remember_media_artifact_path(str(target))
            return {
                "ok": True,
                "relpath": relpath,
                "kind": kind,
                "mime_type": mime,
                "size_bytes": len(body),
                "canvas_path": str(target),
                "auth_source": source,
            }
        except urllib.error.HTTPError as exc:
            errors.append({"base_url": base, "status": exc.code})
        except (OSError, urllib.error.URLError, TimeoutError, ToolError) as exc:
            errors.append({"base_url": base, "error": str(exc)[:240]})
    raise ToolError(
        CODE_UPSTREAM,
        "ComfyUI output capture failed",
        {"attempts": errors},
        retryable=True,
    )


@register_tool(
    "comfyui_output",
    "List ComfyUI outputs, inspect embedded PNG workflow metadata, or capture "
    "an output to a Canvas-ready local artifact. Actions: list, metadata, "
    "capture. This tool is read-only against Omni Studio.",
    category="apps",
)
def comfyui_output(
    action: str = "list",
    relpath: str = "",
    kind: str = "output",
    prompt_id: str = "",
    media_kind: str = "",
    limit: int = 50,
    thumb_width: int = 0,
    timeout_s: float = 30.0,
) -> str:
    requested = str(action or "list").strip().lower().replace("-", "_")
    safe_kind = str(kind or "output").strip().lower()
    if safe_kind not in _OUTPUT_KINDS:
        raise ToolError(CODE_VALIDATION, "invalid output kind", {"valid": sorted(_OUTPUT_KINDS)})
    if requested == "list":
        safe_media_kind = str(media_kind or "").strip().lower()
        if safe_media_kind not in _OUTPUT_MEDIA_KINDS:
            raise ToolError(
                CODE_VALIDATION,
                "invalid output media_kind",
                {"valid": sorted(item for item in _OUTPUT_MEDIA_KINDS if item)},
            )
        query: dict[str, Any] = {
            "kind": safe_kind,
            "limit": max(1, min(int(limit or 50), 500)),
        }
        if str(prompt_id or "").strip():
            query["prompt_id"] = str(prompt_id).strip()
        if safe_media_kind:
            query["media_kind"] = safe_media_kind
        return _json(_call(
            "GET",
            "/api/outputs?" + urllib.parse.urlencode(query),
            timeout_s=timeout_s,
        ))
    safe_relpath = _output_relpath(relpath)
    if requested in {"metadata", "inspect"}:
        path = (
            f"/api/outputs/metadata/{urllib.parse.quote(safe_relpath, safe='/')}?"
            + urllib.parse.urlencode({"kind": safe_kind})
        )
        return _json(_call("GET", path, timeout_s=timeout_s))
    if requested in {"capture", "canvas", "download"}:
        width = max(0, min(int(thumb_width or 0), 2048))
        if width and width < 16:
            width = 16
        return _json(_capture_output(safe_relpath, safe_kind, width, timeout_s))
    raise ToolError(
        CODE_VALIDATION,
        "unknown ComfyUI output action",
        {"valid": ["list", "metadata", "capture"]},
    )


@register_tool(
    "comfyui_preview",
    "Capture the next live ComfyUI sampling preview through Omni Studio and "
    "return a canvas_path for the UI Canvas. The instance must already be "
    "ready and actively generating a preview.",
    category="apps",
)
def comfyui_preview(
    instance_id: str,
    client_id: str = "",
    wait_s: float = 2.0,
    timeout_s: float = 10.0,
) -> str:
    safe_id = _instance_id(instance_id)
    safe_client = _client_id(client_id)
    wait = max(0.1, min(float(wait_s or 2.0), 60.0))
    app = mesh._resolve_app("omni")
    candidates = mesh._candidate_base_urls(app, "omni")
    if not candidates:
        raise ToolError(CODE_UPSTREAM, "Omni Studio has no discoverable endpoint")
    preview_query: dict[str, Any] = {"timeout": f"{wait:g}"}
    if safe_client:
        preview_query["client_id"] = safe_client
    path = (
        f"/api/comfy/{safe_id}/previews/current?"
        + urllib.parse.urlencode(preview_query)
    )
    errors: list[dict[str, Any]] = []
    for base in candidates:
        try:
            auth, source = mesh._auth_headers(
                app,
                "omni",
                base,
                timeout_s=min(max(float(timeout_s or 10.0), 0.5), 5.0),
            )
            req = urllib.request.Request(
                base.rstrip("/") + path,
                headers={
                    "Accept": "image/png,image/jpeg;q=0.9",
                    "User-Agent": "TQ-ComfyUI-Specialist/1",
                    **auth,
                },
                method="GET",
            )
            request_timeout = max(float(timeout_s or 10.0), wait + 2.0)
            with urllib.request.urlopen(
                req,
                timeout=max(0.5, min(request_timeout, 70.0)),
            ) as response:
                mime = str(response.headers.get("Content-Type") or "").split(";", 1)[0].lower()
                if mime not in {"image/jpeg", "image/png"}:
                    raise ToolError(
                        CODE_UPSTREAM,
                        "ComfyUI preview returned an unsupported content type",
                        {"content_type": mime},
                    )
                body = response.read(_PREVIEW_MAX_BYTES + 1)
            if len(body) > _PREVIEW_MAX_BYTES:
                raise ToolError(CODE_UPSTREAM, "ComfyUI preview exceeds the 32 MiB limit")
            target = _preview_target(safe_id, mime)
            target.write_bytes(body)
            mesh._remember_media_artifact_path(str(target))
            return _json({
                "ok": True,
                "instance_id": safe_id,
                "mime_type": mime,
                "size_bytes": len(body),
                "canvas_path": str(target),
                "auth_source": source,
            })
        except urllib.error.HTTPError as exc:
            errors.append({"base_url": base, "status": exc.code})
        except (OSError, urllib.error.URLError, TimeoutError, ToolError) as exc:
            errors.append({"base_url": base, "error": str(exc)[:240]})
    raise ToolError(
        CODE_UPSTREAM,
        "no ComfyUI preview frame was available",
        {"attempts": errors},
        retryable=True,
    )
