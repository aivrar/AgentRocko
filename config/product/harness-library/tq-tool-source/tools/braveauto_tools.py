"""BraveAuto integration tools for the TQ orchestrator.

These tools let a TQ agent treat the sibling BraveAuto app as an external
automation service. BraveAuto keeps owning browser/n8n automation, token
checks, and its own LLM provider secrets; TQ only calls BraveAuto's local HTTP
surface when that app is already running.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from agent.agent_tools import register_tool


def _host_allowed(url: str) -> bool:
    """MAI-001: BraveAuto is a local sibling app reached over loopback/WSL.
    Only those hosts may receive a request — and the local automation token —
    so a model-supplied ``base_url`` can't turn these tools into an SSRF /
    credential-exfiltration primitive against an arbitrary host."""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except (ValueError, AttributeError):
        return False
    if not host:
        return False
    if host in ("127.0.0.1", "localhost", "::1"):
        return True
    try:
        from tools.media_mesh_tools import _allowed_app_host
        return bool(_allowed_app_host(host))
    except Exception:
        return False


def _require_local_host(base: str) -> None:
    """Raise RuntimeError (the convention BraveAuto tools convert to error
    JSON) when ``base`` is not a loopback/known-WSL host."""
    if not _host_allowed(base):
        host = ""
        try:
            host = urllib.parse.urlsplit(base).hostname or base
        except (ValueError, AttributeError):
            host = base
        raise RuntimeError(
            f"BraveAuto base_url host {host!r} is not in the local allowlist "
            "(loopback / known WSL hosts only); refusing to send the local "
            "automation token to an arbitrary host")


DEFAULT_BASE_URL = "http://127.0.0.1:9712"
DEFAULT_UI_ORIGIN = "http://127.0.0.1:9711"
DEFAULT_TOKEN_FILE = "/run/braveauto.token"
MAX_MESSAGE_CHARS = int(os.environ.get("TQ_BRAVEAUTO_MAX_MESSAGE_CHARS", "24000"))
MAX_RESPONSE_CHARS = int(os.environ.get("TQ_BRAVEAUTO_MAX_RESPONSE_CHARS", "12000"))
MAX_TOOL_RESULT_CHARS = int(os.environ.get("TQ_BRAVEAUTO_MAX_TOOL_RESULT_CHARS", "20000"))
MAX_SSE_EVENTS = int(os.environ.get("TQ_BRAVEAUTO_MAX_SSE_EVENTS", "2000"))
AUTOFIT_RESERVED_TOKENS = int(os.environ.get("TQ_BRAVEAUTO_AUTOFIT_RESERVED_TOKENS", "4096"))
AUTOFIT_FALLBACK_AVAILABLE_TOKENS = int(os.environ.get("TQ_BRAVEAUTO_AUTOFIT_FALLBACK_AVAILABLE_TOKENS", "12000"))
_DISCOVERED_BASE_URL: str | None = None
_DISCOVERED_SOURCE: str = ""


def _json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=True, sort_keys=True)


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(minimum, min(maximum, n))


def _bounded_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = default
    if n != n:
        n = default
    return max(minimum, min(maximum, n))


def _module_app_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _safe_load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text("utf-8", errors="ignore"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _normalize_base_url(value: Any) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    if not raw.startswith(("http://", "https://")):
        raw = "http://" + raw
    return raw.rstrip("/")


def _probe_base_url(url: str, timeout_s: float = 0.8) -> bool:
    base = _normalize_base_url(url)
    if not base:
        return False
    headers = {
        "Accept": "application/json",
        "Origin": os.environ.get("TQ_BRAVEAUTO_UI_ORIGIN", DEFAULT_UI_ORIGIN),
        "User-Agent": "TQ-BraveAuto/1",
    }
    req = urllib.request.Request(base.rstrip("/") + "/api/token", headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s):
            return True
    except urllib.error.HTTPError:
        # Any HTTP response means the BraveAuto control service is reachable.
        return True
    except (OSError, urllib.error.URLError):
        return False


def _wsl_braveauto_base_urls() -> Iterable[tuple[str, str]]:
    wsl_exe = _default_wsl_exe()
    if not wsl_exe:
        return
    distro = (os.environ.get("TQ_BRAVEAUTO_DISTRO") or "linbox-BraveAuto").strip()
    script = "hostname -I 2>/dev/null | awk '{print $1}'"
    try:
        raw = subprocess.check_output(
            [wsl_exe, "-d", distro, "--", "bash", "-lc", script],
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
    except (OSError, subprocess.SubprocessError):
        return
    ip = raw.decode("utf-8", errors="ignore").strip().split()
    if ip:
        yield f"http://{ip[0]}:9712", f"wsl:{distro}"


def _iter_service_registry_paths() -> Iterable[Path]:
    seen: set[Path] = set()
    for raw in os.environ.get("TQ_SERVICE_REGISTRY", "").split(os.pathsep):
        if raw.strip():
            path = Path(raw.strip()).expanduser()
            if path not in seen:
                seen.add(path)
                yield path
    root = _module_app_root()
    for path in (
        root / "services.json",
        root.parent / "services.json",
        root.parent / ".services.json",
    ):
        if path not in seen:
            seen.add(path)
            yield path


def _registry_base_urls() -> Iterable[tuple[str, str]]:
    """Yield BraveAuto control URLs from flexible local service registries."""
    keys = ("base_url", "control_url", "api_url", "url")
    for path in _iter_service_registry_paths():
        data = _safe_load_json(path)
        if not data:
            continue
        candidates: list[Any] = []
        for section_key in ("braveauto", "BraveAuto"):
            if isinstance(data.get(section_key), dict):
                candidates.append(data[section_key])
        for section_key in ("services", "apps"):
            section = data.get(section_key)
            if isinstance(section, dict):
                for name in ("braveauto", "BraveAuto"):
                    if isinstance(section.get(name), dict):
                        candidates.append(section[name])
            elif isinstance(section, list):
                candidates.extend(item for item in section if isinstance(item, dict))
        if isinstance(data.get("services"), list):
            candidates.extend(item for item in data["services"] if isinstance(item, dict))
        if isinstance(data.get("name"), str) and data["name"].lower() == "braveauto":
            candidates.append(data)

        for item in candidates:
            name = str(item.get("name") or item.get("id") or item.get("app") or "BraveAuto")
            if name.lower() not in ("braveauto", "brave auto"):
                continue
            for key in keys:
                url = _normalize_base_url(item.get(key))
                if url:
                    yield url, f"registry:{path}"


def _iter_braveauto_dirs() -> Iterable[Path]:
    seen: set[Path] = set()
    for raw in os.environ.get("TQ_BRAVEAUTO_DISCOVERY_DIRS", "").split(os.pathsep):
        if raw.strip():
            path = Path(raw.strip()).expanduser()
            if path not in seen:
                seen.add(path)
                yield path
    root = _module_app_root()
    for path in (
        root.parent / "BraveAuto",
        root.parent / "braveauto",
        root.parent.parent / "BraveAuto",
    ):
        if path not in seen:
            seen.add(path)
            yield path


def _looks_like_braveauto_dir(path: Path) -> bool:
    app_json = _safe_load_json(path / "app.json")
    name = str(app_json.get("name") or app_json.get("title") or "").lower()
    return (
        "braveauto" in name.replace(" ", "")
        and (path / "control.py").exists()
        and (path / "start.sh").exists()
    )


def _sibling_base_urls() -> Iterable[tuple[str, str]]:
    for path in _iter_braveauto_dirs():
        if not _looks_like_braveauto_dir(path):
            continue
        app_json = _safe_load_json(path / "app.json")
        control_port = app_json.get("control_port") or app_json.get("api_port")
        if not control_port:
            try:
                control_port = int(app_json.get("port") or 9711) + 1
            except (TypeError, ValueError):
                control_port = 9712
        yield f"http://127.0.0.1:{int(control_port)}", f"sibling:{path}"


def _discover_braveauto_base_url() -> tuple[str, str]:
    global _DISCOVERED_BASE_URL, _DISCOVERED_SOURCE
    if _DISCOVERED_BASE_URL:
        return _DISCOVERED_BASE_URL, _DISCOVERED_SOURCE
    # Ordinary request/status discovery must not start a stopped WSL distro
    # merely to learn its private IP. Explicit env, registry, sibling metadata,
    # and loopback forwarding are the safe automatic sources. Operators can
    # explicitly enumerate WSL through braveauto_discover(include_wsl=True).
    candidates = [*_registry_base_urls(), *_sibling_base_urls()]
    seen: set[str] = set()
    unique_candidates: list[tuple[str, str]] = []
    for url, source in candidates + [(DEFAULT_BASE_URL, "default")]:
        normalized = _normalize_base_url(url)
        if normalized and normalized not in seen:
            seen.add(normalized)
            unique_candidates.append((normalized, source))

    for url, source in unique_candidates:
        if _probe_base_url(url):
            _DISCOVERED_BASE_URL = url
            _DISCOVERED_SOURCE = source
            return url, source

    for url, source in unique_candidates:
        if url:
            _DISCOVERED_BASE_URL = url
            _DISCOVERED_SOURCE = source
            return url, source
    return DEFAULT_BASE_URL, "default"


def _base_url(value: str = "") -> str:
    explicit = value or os.environ.get("TQ_BRAVEAUTO_BASE_URL", "")
    raw = _normalize_base_url(explicit)
    if not raw:
        raw, _ = _discover_braveauto_base_url()
    return raw.rstrip("/")


def _url(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + "/" + path.lstrip("/")


def _read_token_file() -> str | None:
    env_token = os.environ.get("TQ_BRAVEAUTO_TOKEN", "").strip()
    if env_token:
        return env_token
    path = os.environ.get("TQ_BRAVEAUTO_TOKEN_FILE", DEFAULT_TOKEN_FILE).strip()
    if not path:
        return None
    try:
        token = Path(path).read_text("utf-8", errors="ignore").strip()
    except OSError:
        return None
    return token or None


def _fetch_token(base_url: str, timeout_s: float = 1.5) -> str | None:
    if not _host_allowed(base_url):
        return None
    headers = {
        "Accept": "application/json",
        "Origin": os.environ.get("TQ_BRAVEAUTO_UI_ORIGIN", DEFAULT_UI_ORIGIN),
        "User-Agent": "TQ-BraveAuto/1",
    }
    req = urllib.request.Request(_url(base_url, "/api/token"), headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except (OSError, urllib.error.URLError, urllib.error.HTTPError):
        return None
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return None
    token = data.get("token")
    return token.strip() if isinstance(token, str) and token.strip() else None


def _resolve_token(base_url: str) -> str | None:
    # MAI-001: never resolve/attach the local token for a non-local host.
    if not _host_allowed(base_url):
        return None
    return _read_token_file() or _fetch_token(base_url)


def _headers(base_url: str, token: str | None = None, *, json_body: bool = False) -> dict:
    headers = {
        "Accept": "application/json",
        "User-Agent": "TQ-BraveAuto/1",
    }
    if json_body:
        headers["Content-Type"] = "application/json"
    if token is None:
        token = _resolve_token(base_url)
    # MAI-001: attach the local automation token ONLY to allowed local hosts.
    if token and _host_allowed(base_url):
        headers["X-BraveAuto-Token"] = token
    return headers


def _read_error(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace")
    except Exception:
        raw = ""
    raw = raw.strip()
    if not raw:
        return f"HTTP {exc.code}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return f"HTTP {exc.code}: {raw[:500]}"
    msg = data.get("error") or data.get("message") or raw
    return f"HTTP {exc.code}: {msg}"


def _request_json(
    method: str,
    path: str,
    *,
    body: dict | None = None,
    base_url: str = "",
    timeout_s: float = 10.0,
    token: str | None = None,
) -> dict:
    base = _base_url(base_url)
    _require_local_host(base)
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        _url(base, path),
        data=payload,
        headers=_headers(base, token, json_body=body is not None),
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_read_error(exc)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(str(exc.reason)) from exc
    except OSError as exc:
        raise RuntimeError(str(exc)) from exc
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid JSON response from BraveAuto: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"unexpected JSON response type: {type(data).__name__}")
    return data


def _iter_sse_events(lines: Iterable[bytes]) -> Iterable[tuple[str, dict]]:
    event = "message"
    data_lines: list[str] = []
    for raw_line in lines:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            if data_lines:
                raw_data = "\n".join(data_lines)
                try:
                    data = json.loads(raw_data)
                except json.JSONDecodeError:
                    data = {"raw": raw_data}
                yield event, data if isinstance(data, dict) else {"data": data}
            event = "message"
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip() or "message"
            continue
        if line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].lstrip())
    if data_lines:
        raw_data = "\n".join(data_lines)
        try:
            data = json.loads(raw_data)
        except json.JSONDecodeError:
            data = {"raw": raw_data}
        yield event, data if isinstance(data, dict) else {"data": data}


def _post_sse(
    path: str,
    body: dict,
    *,
    base_url: str,
    timeout_s: float,
    token: str | None,
) -> Iterable[tuple[str, dict]]:
    base = _base_url(base_url)
    _require_local_host(base)
    req = urllib.request.Request(
        _url(base, path),
        data=json.dumps(body).encode("utf-8"),
        headers={
            **_headers(base, token, json_body=True),
            "Accept": "text/event-stream",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            yield from _iter_sse_events(resp)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_read_error(exc)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(str(exc.reason)) from exc
    except OSError as exc:
        raise RuntimeError(str(exc)) from exc


def _truncate_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n<truncated {len(text) - limit} chars>"


def _cap_json_value(value: Any, limit: int = MAX_TOOL_RESULT_CHARS) -> Any:
    try:
        raw = json.dumps(value, ensure_ascii=True, sort_keys=True)
    except TypeError:
        raw = repr(value)
    if len(raw) <= limit:
        return value
    return {
        "truncated": True,
        "original_chars": len(raw),
        "preview_json": raw[:limit],
    }


def _braveauto_tool_result_ok(data: dict) -> bool:
    if not bool(data.get("ok", True)):
        return False
    result = data.get("result")
    if isinstance(result, dict) and result.get("error"):
        return False
    return True


def _call_braveauto_tool(
    tool: str,
    args: dict | None = None,
    *,
    base_url: str = "",
    timeout_s: float = 60.0,
    token: str | None = None,
) -> dict:
    base = _base_url(base_url)
    return _request_json(
        "POST",
        "/api/automation/tools/call",
        body={"tool": tool, "arguments": args or {}},
        base_url=base,
        timeout_s=timeout_s,
        token=token,
    )


def _wait_for_braveauto(base_url: str, timeout_s: int) -> dict:
    deadline = time.time() + max(1, timeout_s)
    last_error = ""
    while time.time() < deadline:
        try:
            data = _request_json(
                "GET",
                "/api/automation/status",
                base_url=base_url,
                timeout_s=3.0,
                token="",
            )
            return {"ok": True, "status": data}
        except RuntimeError as exc:
            last_error = str(exc)
            time.sleep(1.0)
    return {"ok": False, "error": last_error or "timed out waiting for BraveAuto"}


def _default_wsl_exe() -> str:
    exe = shutil.which("wsl.exe") or shutil.which("wsl")
    if exe:
        return exe
    for candidate in (
        "/mnt/c/Windows/System32/wsl.exe",
        "/mnt/c/windows/System32/wsl.exe",
    ):
        if os.path.exists(candidate):
            return candidate
    return ""


def _launch_braveauto_backend(timeout_s: int = 90, distro: str = "") -> dict:
    custom_cmd = os.environ.get("TQ_BRAVEAUTO_LAUNCH_CMD", "").strip()
    if custom_cmd:
        try:
            subprocess.Popen(custom_cmd, shell=True)
        except OSError as exc:
            return {"ok": False, "error": str(exc), "method": "custom"}
        return {"ok": True, "method": "custom", "command": custom_cmd}

    wsl_exe = _default_wsl_exe()
    if not wsl_exe:
        return {"ok": False, "error": "wsl.exe not found and TQ_BRAVEAUTO_LAUNCH_CMD is not set"}
    distro = (distro or os.environ.get("TQ_BRAVEAUTO_DISTRO") or "linbox-BraveAuto").strip()
    app_dir = os.environ.get("TQ_BRAVEAUTO_APP_DIR", "/opt/app").strip() or "/opt/app"
    log_path = os.environ.get("TQ_BRAVEAUTO_LAUNCH_LOG", "/root/.vnc/tq-launch.log")
    bash = (
        f"cd {shlex.quote(app_dir)} && "
        "if [ -s /run/braveauto.pid ] && kill -0 \"$(cat /run/braveauto.pid)\" 2>/dev/null; then exit 0; fi; "
        "mkdir -p /root/.vnc /run && "
        f"nohup bash {shlex.quote(app_dir + '/start.sh')} "
        f">> {shlex.quote(log_path)} 2>&1 < /dev/null &"
    )
    try:
        subprocess.Popen(
            [wsl_exe, "-d", distro, "--", "bash", "-lc", bash],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        return {"ok": False, "error": str(exc), "method": "wsl", "distro": distro}
    return {"ok": True, "method": "wsl", "distro": distro, "timeout_s": timeout_s}


def _ready_tq_endpoint(port: int = 0) -> dict | None:
    try:
        from shared.fleet_controller import list_fleet
        fleet = list_fleet()
    except Exception:
        return None
    endpoints = fleet.get("endpoints") if isinstance(fleet, dict) else None
    if not isinstance(endpoints, list):
        return None
    ready = [
        ep for ep in endpoints
        if isinstance(ep, dict)
        and ep.get("status") == "ready"
        and (not port or int(ep.get("port") or 0) == int(port))
    ]
    if not ready:
        return None
    ready.sort(key=lambda ep: (0 if "chat" in (ep.get("capabilities") or []) else 1, int(ep.get("port") or 0)))
    return ready[0]


def _split_filter(value: str) -> list[str]:
    return [x.strip() for x in (value or "").replace(";", ",").split(",") if x.strip()]


def _approx_token_count(value: Any) -> int:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=True, sort_keys=True)
        except TypeError:
            text = repr(value)
    # Conservative for schema-heavy prompts. Granite's full BraveAuto
    # catalog overflowed 16k even when naive chars/4 looked close.
    return max(1, (len(text) + 2) // 3)


def _engine_base_from_openai_base(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3].rstrip("/")
    return base


def _provider_slot_context(agent_status: dict | None, active_status: dict | None = None) -> dict:
    base = ""
    model = ""
    if isinstance(agent_status, dict):
        base = str(agent_status.get("llm_base_url") or "")
        model = str(agent_status.get("llm_model") or "")
    if not base and isinstance(active_status, dict):
        base = str(active_status.get("base_url") or "")
        model = model or str(active_status.get("model") or "")
    if not base:
        return {"ok": False, "reason": "active provider base_url unknown"}
    props_url = _engine_base_from_openai_base(base) + "/props"
    try:
        req = urllib.request.Request(props_url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            props = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
        return {"ok": False, "base_url": base, "props_url": props_url, "model": model, "reason": str(exc)}
    gen = props.get("default_generation_settings") or {}
    params = gen.get("params") or {}
    slot_ctx = _bounded_int(gen.get("n_ctx") or params.get("n_ctx"), 0, 0, 10_000_000)
    total_slots = _bounded_int(props.get("total_slots"), 1, 1, 10_000)
    return {
        "ok": bool(slot_ctx),
        "base_url": base,
        "props_url": props_url,
        "model": model or props.get("model_alias"),
        "slot_context": slot_ctx,
        "total_slots": total_slots,
        "total_context": slot_ctx * total_slots if slot_ctx else 0,
    }


def _tool_entry_to_openai(item: dict) -> dict:
    return {
        "type": "function",
        "function": {
            "name": item.get("name"),
            "description": item.get("description") or "",
            "parameters": item.get("parameters") or {"type": "object", "properties": {}},
        },
    }


def _estimate_tool_prompt_tokens(tools: list[dict], message: str) -> int:
    openai_tools = [_tool_entry_to_openai(t) for t in tools]
    return (
        _approx_token_count(openai_tools)
        + _approx_token_count(message)
        + 1200  # BraveAuto system instructions + chat-template overhead.
    )


def _infer_relevant_tool_filter(message: str, tools: list[dict], available_tokens: int) -> dict:
    lower = (message or "").lower()
    by_name = {str(t.get("name") or ""): t for t in tools if isinstance(t, dict)}

    def negated(name: str) -> bool:
        forms = {name.lower(), name.lower().replace("_", " ")}
        return any(
            f"do not {form}" in lower
            or f"don't {form}" in lower
            or f"without {form}" in lower
            or f"no {form}" in lower
            for form in forms
        )

    explicit = [name for name in by_name if name and name.lower() in lower and not negated(name)]
    if explicit:
        selected_names = list(explicit)

        def add_name(name: str) -> None:
            if name in by_name and name not in selected_names and not negated(name):
                selected_names.append(name)

        if any(w in lower for w in ("n8n", "workflow", "webhook")):
            add_name("n8n_status")
            add_name("n8n_start_main")
            if any(w in lower for w in ("node", "build", "workflow")):
                add_name("list_node_types")
                add_name("describe_node")
                add_name("build_workflow")
            if any(w in lower for w in ("deploy", "activate", "trigger", "test", "run")):
                add_name("deploy_workflow")
            if "activate" in lower:
                add_name("n8n_activate_workflow")
            if any(w in lower for w in ("trigger", "webhook", "test", "run")):
                add_name("n8n_trigger_webhook")

        selected = [by_name[n] for n in selected_names]
        return {
            "tool_names": selected_names,
            "tool_categories": [],
            "reason": "explicit_tool_names_in_message" if selected_names == explicit else "explicit_tool_names_augmented",
            "estimated_tokens": _estimate_tool_prompt_tokens(selected, message),
        }

    categories: list[str] = []
    def add_cat(cat: str) -> None:
        if cat not in categories:
            categories.append(cat)

    if any(w in lower for w in ("n8n", "workflow", "webhook", "trigger", "node", "credential", "execution")):
        add_cat("n8n")
        if any(w in lower for w in ("workflow", "node", "deploy", "build", "recipe")):
            add_cat("workflow")
    if any(w in lower for w in ("browser", "page", "tab", "click", "type", "navigate", "screenshot", "cdp", "dom", "url", "title", "form")):
        add_cat("browser")
    if any(w in lower for w in ("model", "llm", "lm studio", "provider", "openrouter")):
        add_cat("models")
    add_cat("utility")
    if categories == ["utility"]:
        add_cat("browser")

    selected_by_cat = [t for t in tools if t.get("category") in categories]
    cat_est = _estimate_tool_prompt_tokens(selected_by_cat, message)
    if cat_est <= available_tokens:
        return {
            "tool_names": [],
            "tool_categories": categories,
            "reason": "inferred_categories",
            "estimated_tokens": cat_est,
        }

    core_names = [
        "browser_list_targets", "navigate", "screenshot", "cdp_run",
        "click", "type_text", "key",
        "n8n_status", "n8n_start_main",
        "n8n_activate_workflow", "n8n_trigger_webhook",
        "list_workflows", "list_node_types", "describe_node", "build_workflow", "deploy_workflow",
        "now", "sleep",
    ]
    if "workflow" not in categories:
        core_names = [n for n in core_names if n not in {"list_workflows", "list_node_types", "describe_node", "build_workflow", "deploy_workflow"}]
    if "n8n" not in categories:
        core_names = [n for n in core_names if not n.startswith("n8n_")]
    if "browser" not in categories:
        core_names = [n for n in core_names if n not in {"browser_list_targets", "navigate", "screenshot", "cdp_run", "click", "type_text", "key"}]
    selected_names = [n for n in core_names if n in by_name]
    selected = [by_name[n] for n in selected_names]
    return {
        "tool_names": selected_names,
        "tool_categories": [],
        "reason": "core_tool_names_after_category_catalog_too_large",
        "estimated_tokens": _estimate_tool_prompt_tokens(selected, message),
        "category_estimated_tokens": cat_est,
        "category_attempt": categories,
    }


def _autofit_braveauto_tools(
    *,
    base_url: str,
    token: str | None,
    message: str,
    agent_status: dict | None,
    active_status: dict | None,
    mode: str,
) -> dict:
    fit_mode = (mode or "auto").strip().lower()
    if fit_mode in ("off", "none", "full"):
        return {"enabled": False, "mode": fit_mode, "reason": "disabled"}

    ctx = _provider_slot_context(agent_status, active_status)
    context_ok = bool(ctx.get("ok"))
    if context_ok:
        slot_ctx = int(ctx.get("slot_context") or 0)
        reserved = _bounded_int(AUTOFIT_RESERVED_TOKENS, 4096, 512, 100_000)
        available = max(512, slot_ctx - reserved)
    else:
        slot_ctx = 0
        available = _bounded_int(AUTOFIT_FALLBACK_AVAILABLE_TOKENS, 12000, 1024, 100_000)
    try:
        catalog = _request_json("GET", "/api/automation/tools/list", base_url=base_url, timeout_s=10.0, token=token)
    except RuntimeError as exc:
        return {"enabled": False, "mode": fit_mode, "reason": f"catalog_unavailable: {exc}", "context": ctx}
    tools = [t for t in catalog.get("tools", []) if isinstance(t, dict)]
    full_est = _estimate_tool_prompt_tokens(tools, message)
    lower_msg = (message or "").lower()
    full_catalog_requested = any(
        phrase in lower_msg
        for phrase in (
            "all tools",
            "full tool",
            "full catalog",
            "unrestricted tools",
            "any available tool",
        )
    )
    if context_ok and fit_mode == "auto" and full_est <= available and full_catalog_requested:
        return {
            "enabled": False,
            "mode": fit_mode,
            "reason": "full_catalog_requested_and_fits",
            "slot_context": slot_ctx,
            "available_tokens": available,
            "full_estimated_tokens": full_est,
            "tool_count": len(tools),
        }

    chosen = _infer_relevant_tool_filter(message, tools, available)
    reason = chosen.get("reason")
    if not context_ok:
        reason = f"{reason}_context_unknown"
    elif fit_mode == "auto" and full_est <= available:
        reason = f"{reason}_despite_full_catalog_fit"
    return {
        "enabled": True,
        "mode": fit_mode,
        "reason": reason,
        "slot_context": slot_ctx,
        "available_tokens": available,
        "full_estimated_tokens": full_est,
        "selected_estimated_tokens": chosen.get("estimated_tokens"),
        "tool_count": len(tools),
        "tool_names": chosen.get("tool_names") or [],
        "tool_categories": chosen.get("tool_categories") or [],
        "context": ctx,
    }


@register_tool(
    "braveauto_discover",
    "Show how TQ will find the BraveAuto control API, including env, registry, sibling metadata, and fallback candidates.",
    category="automation",
)
def braveauto_discover(probe: bool = True, include_wsl: bool = False) -> str:
    """Report BraveAuto discovery candidates.

    probe: when true, perform a short read-only /api/automation/status check
    for each candidate. This never launches BraveAuto.
    include_wsl: when true, explicitly query the configured BraveAuto WSL
    distro for its private IP. This can start a stopped WSL distro, so it is
    disabled by default.
    """
    env_url = _normalize_base_url(os.environ.get("TQ_BRAVEAUTO_BASE_URL", ""))
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(url: str, source: str) -> None:
        url = _normalize_base_url(url)
        if not url or url in seen:
            return
        seen.add(url)
        candidates.append({"base_url": url, "source": source})

    if env_url:
        add(env_url, "env:TQ_BRAVEAUTO_BASE_URL")
    for url, source in _registry_base_urls():
        add(url, source)
    for url, source in _sibling_base_urls():
        add(url, source)
    if include_wsl:
        for url, source in _wsl_braveauto_base_urls():
            add(url, source)
    add(DEFAULT_BASE_URL, "default")

    chosen = candidates[0]["base_url"] if candidates else DEFAULT_BASE_URL
    for item in candidates:
        if not probe:
            continue
        try:
            status = _request_json(
                "GET",
                "/api/automation/status",
                base_url=item["base_url"],
                timeout_s=1.0,
                token="",
            )
            item["reachable"] = True
            item["status_preview"] = _cap_json_value(status, 1200)
        except RuntimeError as exc:
            item["reachable"] = False
            item["error"] = str(exc)
    if probe:
        for item in candidates:
            if item.get("reachable"):
                chosen = item["base_url"]
                break
    for item in candidates:
        if item["base_url"] == chosen:
            item["chosen"] = True

    return _json({
        "ok": True,
        "chosen_base_url": chosen,
        "candidates": candidates,
        "notes": [
            "Set TQ_BRAVEAUTO_BASE_URL to force a control API URL.",
            "Set TQ_SERVICE_REGISTRY or place services.json beside the apps to make moved installs explicit.",
            "Sibling discovery reads BraveAuto/app.json and derives control_port from api_port/control_port or port+1.",
            "WSL IP enumeration is disabled by default because querying a stopped distro can start its VM; pass include_wsl=true explicitly when wanted.",
        ],
    })


@register_tool(
    "braveauto_status",
    "Check whether the sibling BraveAuto app is reachable and report its automation, active LLM, and agent status.",
    category="automation",
)
def braveauto_status(base_url: str = "", include_tools: bool = False) -> str:
    """Return BraveAuto status.

    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    include_tools: include BraveAuto tool count/categories when true.
    """
    base = _base_url(base_url)
    result: dict[str, Any] = {
        "ok": True,
        "base_url": base,
        "reachable": False,
        "degraded": False,
        "token_available": False,
        "status": None,
        "active_llm": None,
        "agent_status": None,
        "tools": None,
        "errors": [],
    }
    try:
        result["status"] = _cap_json_value(
            _request_json(
                "GET",
                "/api/automation/status",
                base_url=base,
                timeout_s=3.0,
                token="",
            ),
            12000,
        )
        result["reachable"] = True
    except RuntimeError as exc:
        result["ok"] = False
        result["errors"].append({"check": "status", "error": str(exc)})
        return _json(result)

    token = _resolve_token(base)
    result["token_available"] = bool(token)
    checks = [
        ("active_llm", "GET", "/api/automation/llm/active"),
        ("agent_status", "GET", "/api/automation/agent/status"),
    ]
    if include_tools:
        checks.append(("tools", "GET", "/api/automation/tools/list"))
    for key, method, path in checks:
        try:
            data = _request_json(method, path, base_url=base, timeout_s=4.0, token=token)
            if key == "tools":
                result[key] = {
                    "count": data.get("count"),
                    "categories": data.get("categories"),
                }
            else:
                result[key] = _cap_json_value(data, 12000)
        except RuntimeError as exc:
            result["degraded"] = True
            result["errors"].append({"check": key, "error": str(exc)})
    return _json(result)


@register_tool(
    "braveauto_ensure_app",
    "Ensure the sibling BraveAuto automation service is reachable; optionally launch its backend if it is down.",
    category="automation",
    parallel_safe=False,
)
def braveauto_ensure_app(
    base_url: str = "",
    launch_if_down: bool = True,
    timeout_s: int = 90,
    distro: str = "",
) -> str:
    """Ensure BraveAuto control is reachable.

    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    launch_if_down: when true, start BraveAuto's backend services if status is unreachable.
    timeout_s: max seconds to wait for BraveAuto to answer after launch.
    distro: WSL distro name for BraveAuto, default linbox-BraveAuto.
    """
    base = _base_url(base_url)
    timeout_s = _bounded_int(timeout_s, 90, 5, 300)
    initial = _wait_for_braveauto(base, 2)
    if initial.get("ok"):
        return _json({
            "ok": True,
            "base_url": base,
            "already_running": True,
            "launched": False,
            "status": initial.get("status"),
        })
    if not launch_if_down:
        return _json({
            "ok": False,
            "base_url": base,
            "already_running": False,
            "launched": False,
            "error": initial.get("error"),
        })
    launch = _launch_braveauto_backend(timeout_s=timeout_s, distro=distro)
    if not launch.get("ok"):
        return _json({"ok": False, "base_url": base, "launched": False, "launch": launch})
    waited = _wait_for_braveauto(base, timeout_s)
    return _json({
        "ok": bool(waited.get("ok")),
        "base_url": base,
        "already_running": False,
        "launched": True,
        "launch": launch,
        "status": waited.get("status"),
        "error": waited.get("error"),
    })


@register_tool(
    "braveauto_n8n_start",
    "Start or adopt BraveAuto's n8n main instance and return its status. Use before deploying or running n8n workflows.",
    category="automation",
    parallel_safe=False,
)
def braveauto_n8n_start(
    base_url: str = "",
    ensure_app: bool = True,
    timeout_s: int = 120,
) -> str:
    """Start BraveAuto n8n main.

    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    ensure_app: ensure BraveAuto is reachable first.
    timeout_s: max seconds to wait for n8n main to report running.
    """
    base = _base_url(base_url)
    timeout_s = _bounded_int(timeout_s, 120, 5, 300)
    if ensure_app:
        ensured = json.loads(braveauto_ensure_app(base_url=base, launch_if_down=True, timeout_s=timeout_s))
        if not ensured.get("ok"):
            return _json({"ok": False, "base_url": base, "stage": "ensure_app", "ensure_app": ensured})
    token = _resolve_token(base)
    try:
        before = _call_braveauto_tool("n8n_status", base_url=base, timeout_s=15.0, token=token)
    except RuntimeError as exc:
        before = {"ok": False, "error": str(exc)}
    main = (before.get("result") or {}).get("main") if isinstance(before.get("result"), dict) else None
    if isinstance(main, dict) and main.get("running"):
        return _json({"ok": True, "base_url": base, "already_running": True, "status": before.get("result")})
    try:
        start = _call_braveauto_tool("n8n_start_main", base_url=base, timeout_s=timeout_s, token=token)
    except RuntimeError as exc:
        return _json({"ok": False, "base_url": base, "stage": "n8n_start_main", "error": str(exc), "before": before})

    deadline = time.time() + timeout_s
    last = start
    while time.time() < deadline:
        try:
            last = _call_braveauto_tool("n8n_status", base_url=base, timeout_s=15.0, token=token)
            main = (last.get("result") or {}).get("main") if isinstance(last.get("result"), dict) else None
            if isinstance(main, dict) and main.get("running"):
                return _json({
                    "ok": True,
                    "base_url": base,
                    "already_running": False,
                    "start": _cap_json_value(start, 12000),
                    "status": last.get("result"),
                })
        except RuntimeError as exc:
            last = {"ok": False, "error": str(exc)}
        time.sleep(1.0)
    return _json({
        "ok": False,
        "base_url": base,
        "stage": "wait_n8n_running",
        "start": _cap_json_value(start, 12000),
        "last_status": _cap_json_value(last, 12000),
    })


@register_tool(
    "braveauto_llm_status",
    "Report BraveAuto's active LLM provider, agent LLM state, LM Studio status, and optionally downloaded LM Studio models.",
    category="automation",
)
def braveauto_llm_status(base_url: str = "", include_models: bool = False) -> str:
    """Return BraveAuto LLM readiness information.

    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    include_models: include downloaded LM Studio model paths when true.
    """
    base = _base_url(base_url)
    token = _resolve_token(base)
    result: dict[str, Any] = {
        "ok": True,
        "base_url": base,
        "active_llm": None,
        "agent_status": None,
        "lm_studio_status": None,
        "lm_studio_models": None,
        "errors": [],
    }
    checks = [
        ("active_llm", lambda: _request_json("GET", "/api/automation/llm/active", base_url=base, timeout_s=6.0, token=token)),
        ("agent_status", lambda: _request_json("GET", "/api/automation/agent/status", base_url=base, timeout_s=6.0, token=token)),
        ("lm_studio_status", lambda: _call_braveauto_tool("lm_studio_status", base_url=base, timeout_s=20.0, token=token)),
    ]
    if include_models:
        checks.append(("lm_studio_models", lambda: _call_braveauto_tool("lm_studio_models", base_url=base, timeout_s=30.0, token=token)))
    for key, fn in checks:
        try:
            result[key] = _cap_json_value(fn(), 20000)
        except RuntimeError as exc:
            result["ok"] = False
            result["errors"].append({"check": key, "error": str(exc)})
    return _json(result)


@register_tool(
    "braveauto_llm_set",
    "Set BraveAuto's active LLM provider, optionally loading an LM Studio model first.",
    category="automation",
    parallel_safe=False,
)
def braveauto_llm_set(
    provider: str = "lmstudio",
    model: str = "",
    ref: str = "",
    base_url: str = "",
    ensure_app: bool = True,
    load_lmstudio_model: bool = False,
    model_path: str = "",
    context_length: int = 4096,
    gpu_mode: str = "auto",
    ttl_s: int = 86400,
    timeout_s: int = 600,
) -> str:
    """Set BraveAuto's active LLM provider.

    provider: local, lmstudio, openrouter, custom, or empty to clear.
    model: model identifier for the active provider.
    ref: OpenRouter key label or Custom endpoint label.
    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    ensure_app: ensure BraveAuto is reachable first.
    load_lmstudio_model: when true, call BraveAuto lm_studio_load before switching.
    model_path: LM Studio downloaded model path from braveauto_llm_status(include_models=true).
    context_length: LM Studio context length when loading.
    gpu_mode: LM Studio GPU mode, e.g. auto, single:0, split:all.
    ttl_s: LM Studio auto-unload TTL seconds.
    timeout_s: max seconds for model load and provider switch.
    """
    base = _base_url(base_url)
    timeout_s = _bounded_int(timeout_s, 600, 10, 1800)
    provider = (provider or "").strip() or None
    if provider not in (None, "local", "lmstudio", "openrouter", "custom"):
        return _json({"ok": False, "base_url": base, "error": f"invalid provider: {provider!r}"})
    if ensure_app:
        ensured = json.loads(braveauto_ensure_app(base_url=base, launch_if_down=True, timeout_s=min(timeout_s, 180)))
        if not ensured.get("ok"):
            return _json({"ok": False, "base_url": base, "stage": "ensure_app", "ensure_app": ensured})

    token = _resolve_token(base)
    load_result = None
    if provider == "lmstudio" and load_lmstudio_model:
        if not model_path.strip():
            return _json({"ok": False, "base_url": base, "error": "model_path is required when load_lmstudio_model=true"})
        load_args = {
            "model_path": model_path.strip(),
            "gpu_mode": gpu_mode.strip() or "auto",
            "context_length": _bounded_int(context_length, 4096, 512, 1048576),
            "ttl_s": _bounded_int(ttl_s, 86400, 60, 604800),
            "flash_attention": True,
        }
        try:
            load_result = _call_braveauto_tool(
                "lm_studio_load",
                load_args,
                base_url=base,
                timeout_s=timeout_s,
                token=token,
            )
        except RuntimeError as exc:
            return _json({"ok": False, "base_url": base, "stage": "lm_studio_load", "error": str(exc)})
        if not _braveauto_tool_result_ok(load_result):
            return _json({
                "ok": False,
                "base_url": base,
                "stage": "lm_studio_load",
                "load": _cap_json_value(load_result, 20000),
            })
        if not model.strip():
            loaded = load_result.get("result")
            if isinstance(loaded, dict):
                model = (
                    str(loaded.get("identifier") or loaded.get("model_id") or loaded.get("path") or "").strip()
                )

    args = {
        "provider": provider,
        "ref": ref.strip() or None,
        "model": model.strip() or None,
    }
    try:
        switched = _call_braveauto_tool(
            "switch_active_provider",
            args,
            base_url=base,
            timeout_s=30.0,
            token=token,
        )
    except RuntimeError as exc:
        return _json({"ok": False, "base_url": base, "stage": "switch_active_provider", "error": str(exc)})
    ok = _braveauto_tool_result_ok(switched)
    return _json({
        "ok": ok,
        "base_url": base,
        "provider": provider,
        "model": model.strip() or None,
        "load": _cap_json_value(load_result, 20000),
        "switch": _cap_json_value(switched, 20000),
        "status": json.loads(braveauto_llm_status(base_url=base, include_models=False)),
    })


@register_tool(
    "braveauto_llm_use_tq",
    "Point BraveAuto's active LLM at a currently loaded TQ fleet model through an OpenAI-compatible endpoint.",
    category="automation",
    parallel_safe=False,
)
def braveauto_llm_use_tq(
    port: int = 0,
    model: str = "",
    label: str = "TQ active model",
    base_url: str = "",
    endpoint_base_url: str = "",
    ensure_app: bool = True,
    test_endpoint: bool = True,
    timeout_s: int = 60,
) -> str:
    """Configure BraveAuto to use TQ's loaded model as a custom provider.

    port: TQ model port. When 0, use the first ready TQ fleet endpoint.
    model: model id to send to the OpenAI-compatible endpoint. Defaults to the fleet model name.
    label: BraveAuto custom provider label to add/replace.
    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    endpoint_base_url: explicit OpenAI-compatible /v1 URL for BraveAuto to call. Defaults to http://localhost:<port>/v1.
    ensure_app: ensure BraveAuto is reachable first.
    test_endpoint: have BraveAuto test the endpoint before switching.
    timeout_s: request timeout for endpoint test and switching.
    """
    base = _base_url(base_url)
    timeout_s = _bounded_int(timeout_s, 60, 5, 300)
    if ensure_app:
        ensured = json.loads(braveauto_ensure_app(base_url=base, launch_if_down=True, timeout_s=timeout_s))
        if not ensured.get("ok"):
            return _json({"ok": False, "base_url": base, "stage": "ensure_app", "ensure_app": ensured})

    endpoint = _ready_tq_endpoint(port)
    if endpoint is None and not endpoint_base_url.strip():
        return _json({
            "ok": False,
            "base_url": base,
            "error": "no ready TQ fleet endpoint found; load a TQ model or pass endpoint_base_url",
            "port": port,
        })
    resolved_port = int(port or (endpoint or {}).get("port") or 0)
    resolved_model = (model or (endpoint or {}).get("model") or "tq-model").strip()
    if endpoint_base_url.strip():
        tq_base = endpoint_base_url.strip().rstrip("/")
    else:
        host = os.environ.get("TQ_BRAVEAUTO_TQ_HOST", "localhost").strip() or "localhost"
        tq_base = f"http://{host}:{resolved_port}/v1"
    label = (label or "TQ active model").strip()
    token = _resolve_token(base)

    test = None
    if test_endpoint:
        try:
            test = _request_json(
                "POST",
                "/api/automation/llm/openai/test",
                body={"base_url": tq_base, "api_key": "", "model": resolved_model},
                base_url=base,
                timeout_s=timeout_s,
                token=token,
            )
        except RuntimeError as exc:
            return _json({
                "ok": False,
                "base_url": base,
                "stage": "test_endpoint",
                "endpoint_base_url": tq_base,
                "model": resolved_model,
                "error": str(exc),
            })
        if not test.get("ok"):
            return _json({
                "ok": False,
                "base_url": base,
                "stage": "test_endpoint",
                "endpoint_base_url": tq_base,
                "model": resolved_model,
                "test": _cap_json_value(test, 12000),
            })

    try:
        added = _request_json(
            "POST",
            "/api/automation/llm/openai/custom/add",
            body={"label": label, "base_url": tq_base, "api_key": "", "model": resolved_model},
            base_url=base,
            timeout_s=20.0,
            token=token,
        )
        active = _request_json(
            "POST",
            "/api/automation/llm/openai/custom/active",
            body={"label": label},
            base_url=base,
            timeout_s=20.0,
            token=token,
        )
        switched = _call_braveauto_tool(
            "switch_active_provider",
            {"provider": "custom", "ref": label, "model": resolved_model},
            base_url=base,
            timeout_s=20.0,
            token=token,
        )
    except RuntimeError as exc:
        return _json({
            "ok": False,
            "base_url": base,
            "stage": "activate_custom",
            "endpoint_base_url": tq_base,
            "model": resolved_model,
            "error": str(exc),
            "test": _cap_json_value(test, 12000),
        })
    ok = bool(added.get("ok")) and bool(active.get("ok")) and _braveauto_tool_result_ok(switched)
    return _json({
        "ok": ok,
        "base_url": base,
        "label": label,
        "endpoint_base_url": tq_base,
        "model": resolved_model,
        "tq_endpoint": _cap_json_value(endpoint, 12000),
        "test": _cap_json_value(test, 12000),
        "custom_add": _cap_json_value(added, 12000),
        "custom_active": _cap_json_value(active, 12000),
        "switch": _cap_json_value(switched, 12000),
        "status": json.loads(braveauto_llm_status(base_url=base, include_models=False)),
    })


@register_tool(
    "braveauto_tools_list",
    "List BraveAuto automation tools so the TQ agent can decide which browser or n8n capability to ask BraveAuto to use.",
    category="automation",
)
def braveauto_tools_list(
    base_url: str = "",
    category: str = "",
    name_filter: str = "",
    limit: int = 120,
) -> str:
    """List BraveAuto tools.

    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    category: optional exact category filter.
    name_filter: optional case-insensitive substring filter against name/description.
    limit: max returned tools, clamped to 1..300.
    """
    base = _base_url(base_url)
    token = _resolve_token(base)
    limit = _bounded_int(limit, 120, 1, 300)
    try:
        data = _request_json("GET", "/api/automation/tools/list", base_url=base, timeout_s=10.0, token=token)
    except RuntimeError as exc:
        return _json({"ok": False, "base_url": base, "error": str(exc)})

    tools = data.get("tools") or []
    if not isinstance(tools, list):
        tools = []
    cat = category.strip().lower()
    needle = name_filter.strip().lower()
    filtered = []
    for item in tools:
        if not isinstance(item, dict):
            continue
        item_cat = str(item.get("category", "")).lower()
        text = (str(item.get("name", "")) + " " + str(item.get("description", ""))).lower()
        if cat and item_cat != cat:
            continue
        if needle and needle not in text:
            continue
        filtered.append({
            "name": item.get("name"),
            "category": item.get("category"),
            "destructive": bool(item.get("destructive")),
            "description": _truncate_text(str(item.get("description", "")), 240),
            "parameters": item.get("parameters"),
        })
        if len(filtered) >= limit:
            break
    return _json({
        "ok": True,
        "base_url": base,
        "returned": len(filtered),
        "total": data.get("count", len(tools)),
        "categories": data.get("categories"),
        "tools": filtered,
    })


@register_tool(
    "braveauto_agent_chat",
    "Ask BraveAuto's own automation agent to perform a browser/n8n task through its OpenAI-compatible provider and tool registry.",
    category="automation",
    parallel_safe=False,
)
def braveauto_agent_chat(
    message: str,
    base_url: str = "",
    session_id: str = "",
    mode: str = "auto",
    budget: int = 12,
    temperature: float = 0.3,
    tool_names: str = "",
    tool_categories: str = "",
    tool_fit_mode: str = "auto",
    timeout_s: int = 300,
    max_response_chars: int = MAX_RESPONSE_CHARS,
) -> str:
    """Send a task to BraveAuto's SSE chat orchestrator.

    message: natural-language task for BraveAuto.
    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    session_id: optional BraveAuto session id to continue.
    mode: auto, hybrid, or step. Use auto for unattended tool work.
    budget: max BraveAuto tool calls for this turn, clamped to 1..100.
    temperature: BraveAuto LLM temperature, clamped to 0..2.
    tool_names: optional comma-separated BraveAuto tool allowlist for small-context models.
    tool_categories: optional comma-separated categories such as browser,utility,n8n,workflow.
    tool_fit_mode: auto filters tools when the active model's per-slot context is too small; compact always filters; full/off never filters.
    timeout_s: read timeout for the streaming call, clamped to 10..900.
    max_response_chars: assistant text cap in this tool result.
    """
    base = _base_url(base_url)
    msg = (message or "").strip()
    if not msg:
        return _json({"ok": False, "base_url": base, "error": "message is required"})
    if len(msg) > MAX_MESSAGE_CHARS:
        return _json({
            "ok": False,
            "base_url": base,
            "error": f"message too large: {len(msg)} chars > {MAX_MESSAGE_CHARS}",
        })
    if mode not in ("auto", "hybrid", "step"):
        mode = "auto"
    body = {
        "message": msg,
        "mode": mode,
        "budget": _bounded_int(budget, 12, 1, 100),
        "temperature": _bounded_float(temperature, 0.3, 0.0, 2.0),
    }
    if session_id.strip():
        body["session_id"] = session_id.strip()
    names = _split_filter(tool_names)
    categories = _split_filter(tool_categories)
    if names:
        body["tool_names"] = names
    if categories:
        body["tool_categories"] = categories
    timeout_s = _bounded_int(timeout_s, 300, 10, 900)
    response_limit = _bounded_int(max_response_chars, MAX_RESPONSE_CHARS, 1000, 50000)
    token = _resolve_token(base)
    try:
        agent_status = _request_json(
            "GET",
            "/api/automation/agent/status",
            base_url=base,
            timeout_s=4.0,
            token=token,
        )
    except RuntimeError:
        agent_status = None
    active_status: dict[str, Any] | None = None
    if isinstance(agent_status, dict) and agent_status.get("llm_running") is False and not agent_status.get("llm_model"):
        try:
            active_status = _request_json(
                "GET",
                "/api/automation/llm/active",
                base_url=base,
                timeout_s=4.0,
                token=token,
            )
        except RuntimeError:
            active_status = None
        active_ready = bool(
            isinstance(active_status, dict)
            and active_status.get("base_url")
            and active_status.get("model")
        )
        if active_ready:
            agent_status = dict(agent_status)
            agent_status["llm_running"] = True
            agent_status["llm_model"] = active_status.get("model")
            agent_status["llm_provider"] = active_status.get("provider")
            agent_status["llm_base_url"] = active_status.get("base_url")
        else:
            return _json({
                "ok": False,
                "base_url": base,
                "session_id": session_id.strip(),
                "error": "BraveAuto agent has no active LLM provider/model; direct BraveAuto tools may still work.",
                "agent_status": _cap_json_value(agent_status, 8000),
                "active_llm": _cap_json_value(active_status, 4000),
            })

    tool_fit: dict[str, Any] = {
        "enabled": False,
        "mode": tool_fit_mode,
        "reason": "explicit_filter" if (names or categories) else "not_evaluated",
    }
    if not names and not categories:
        tool_fit = _autofit_braveauto_tools(
            base_url=base,
            token=token,
            message=msg,
            agent_status=agent_status,
            active_status=active_status,
            mode=tool_fit_mode,
        )
        if tool_fit.get("enabled"):
            names = list(tool_fit.get("tool_names") or [])
            categories = list(tool_fit.get("tool_categories") or [])
            if names:
                body["tool_names"] = names
            if categories:
                body["tool_categories"] = categories

    tokens: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    usage: dict[str, Any] | None = None
    done_reason = ""
    current_session = session_id.strip()
    assistant_end = ""
    events_seen = 0
    started = time.time()
    try:
        for event, data in _post_sse(
            "/api/automation/agent/chat",
            body,
            base_url=base,
            timeout_s=timeout_s,
            token=token,
        ):
            events_seen += 1
            if events_seen > MAX_SSE_EVENTS:
                errors.append({"event": "limit", "message": f"stopped after {MAX_SSE_EVENTS} SSE events"})
                done_reason = "event_limit"
                break
            if event == "session":
                current_session = str(data.get("session_id") or current_session)
            elif event in ("token", "reasoning_token"):
                text = data.get("text") or data.get("content") or data.get("delta") or ""
                if isinstance(text, str):
                    tokens.append(text)
            elif event == "assistant_end":
                content = data.get("content")
                if isinstance(content, str):
                    assistant_end = content
                done_reason = "assistant_end"
            elif event == "tool_call_start":
                tool_calls.append({
                    "name": data.get("name"),
                    "arguments": _cap_json_value(data.get("arguments"), 3000),
                    "status": "started",
                })
            elif event == "tool_call_result":
                tool_calls.append({
                    "name": data.get("name"),
                    "result": _cap_json_value(data.get("result"), 5000),
                    "duration_ms": data.get("duration_ms"),
                    "status": "ok",
                })
            elif event == "tool_call_error":
                error_text = data.get("error") or data.get("message")
                tool_calls.append({
                    "name": data.get("name"),
                    "error": error_text,
                    "status": "error",
                })
                errors.append({
                    "event": "tool_call_error",
                    "name": data.get("name"),
                    "error": error_text,
                })
            elif event == "usage":
                usage = data
            elif event in ("error", "session_busy", "budget_exhausted"):
                errors.append({"event": event, "data": data})
                done_reason = event
                if event in ("error", "session_busy"):
                    break
            elif event == "done":
                done_reason = data.get("reason") or "done"
                break
    except RuntimeError as exc:
        return _json({
            "ok": False,
            "base_url": base,
            "error": str(exc),
            "session_id": current_session,
            "tool_fit": _cap_json_value(tool_fit, 4000),
        })

    content = assistant_end or "".join(tokens)
    return _json({
        "ok": not errors or done_reason in ("budget_exhausted",),
        "base_url": base,
        "session_id": current_session,
        "mode": mode,
        "done_reason": done_reason or "stream_closed",
        "content": _truncate_text(content, response_limit),
        "tool_calls": tool_calls[-80:],
        "usage": usage,
        "events_seen": events_seen,
        "elapsed_ms": int((time.time() - started) * 1000),
        "errors": errors,
        "tool_fit": _cap_json_value(tool_fit, 4000),
    })


@register_tool(
    "braveauto_tool_call",
    "Call one BraveAuto automation tool directly. Destructive tools are blocked unless allow_destructive is true.",
    category="automation",
    parallel_safe=False,
)
def braveauto_tool_call(
    tool: str,
    arguments_json: str = "{}",
    base_url: str = "",
    allow_destructive: bool = False,
    timeout_s: int = 60,
) -> str:
    """Invoke one BraveAuto tool directly.

    tool: BraveAuto tool name.
    arguments_json: JSON object string passed as BraveAuto tool arguments.
    base_url: BraveAuto control URL, usually http://127.0.0.1:9712.
    allow_destructive: must be true to call a BraveAuto tool marked destructive.
    timeout_s: request timeout, clamped to 3..300.
    """
    base = _base_url(base_url)
    name = (tool or "").strip()
    if not name:
        return _json({"ok": False, "base_url": base, "error": "tool is required"})
    try:
        args = json.loads(arguments_json or "{}")
    except json.JSONDecodeError as exc:
        return _json({"ok": False, "base_url": base, "tool": name, "error": f"arguments_json is not valid JSON: {exc}"})
    if not isinstance(args, dict):
        return _json({"ok": False, "base_url": base, "tool": name, "error": "arguments_json must decode to an object"})

    token = _resolve_token(base)
    try:
        catalog = _request_json("GET", "/api/automation/tools/list", base_url=base, timeout_s=10.0, token=token)
    except RuntimeError as exc:
        return _json({"ok": False, "base_url": base, "tool": name, "error": str(exc)})

    by_name = catalog.get("tools_by_name") if isinstance(catalog, dict) else None
    entry = by_name.get(name) if isinstance(by_name, dict) else None
    if not isinstance(entry, dict):
        return _json({"ok": False, "base_url": base, "tool": name, "error": "unknown BraveAuto tool"})
    if bool(entry.get("destructive")) and not allow_destructive:
        return _json({
            "ok": False,
            "base_url": base,
            "tool": name,
            "error": "destructive BraveAuto tool blocked; set allow_destructive=true only when the user explicitly approves",
            "category": entry.get("category"),
        })

    timeout_s = _bounded_int(timeout_s, 60, 3, 300)
    try:
        data = _request_json(
            "POST",
            "/api/automation/tools/call",
            body={"tool": name, "arguments": args},
            base_url=base,
            timeout_s=timeout_s,
            token=token,
        )
    except RuntimeError as exc:
        return _json({"ok": False, "base_url": base, "tool": name, "error": str(exc)})
    return _json({
        "ok": bool(data.get("ok", True)),
        "base_url": base,
        "tool": name,
        "duration_ms": data.get("duration_ms"),
        "result": _cap_json_value(data.get("result")),
        "error": data.get("error"),
    })
