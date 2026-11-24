"""Sibling app capability discovery for TQ agents.

This is intentionally read-only. It lets an agent discover which local apps
exist and what they are likely good at before choosing BraveAuto, media tools,
TTS, or future app-specific integrations.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from agent.agent_tools import register_tool

_SECRET_KEY_RE = re.compile(r"(token|secret|api[_-]?key|authorization|password|credential)", re.I)


def _json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=True, sort_keys=True)


def _app_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _safe_load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text("utf-8", errors="ignore"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _normalize_url(value: Any) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    if not raw.startswith(("http://", "https://")):
        raw = "http://" + raw
    return raw.rstrip("/")


def _port_from_url(value: str) -> int | None:
    try:
        parsed = urllib.parse.urlsplit(value)
    except ValueError:
        return None
    return parsed.port


def _win_path_to_current_os(raw: str) -> Path:
    if os.name == "nt":
        return Path(raw)
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", str(raw or ""))
    if match:
        drive = match.group(1).lower()
        rest = match.group(2).replace("\\", "/")
        return Path(f"/mnt/{drive}/{rest}")
    return Path(raw)


def _iter_app_dirs() -> Iterable[Path]:
    seen: set[Path] = set()
    for raw in os.environ.get("TQ_APP_DISCOVERY_DIRS", "").split(os.pathsep):
        if raw.strip():
            path = _win_path_to_current_os(raw.strip()).expanduser()
            if path not in seen:
                seen.add(path)
                yield path
    if os.environ.get("TQ_APP_DISCOVERY_SCAN_SIBLINGS", "").strip() != "1":
        return
    apps_root = _app_root().parent
    if apps_root.is_dir():
        for child in sorted(apps_root.iterdir()):
            if child.is_dir() and child not in seen:
                seen.add(child)
                yield child


def _integration_config_paths() -> Iterable[Path]:
    seen: set[Path] = set()
    for raw in os.environ.get("TQ_APP_INTEGRATIONS", "").split(os.pathsep):
        if raw.strip():
            path = _win_path_to_current_os(raw.strip()).expanduser()
            if path not in seen:
                seen.add(path)
                yield path
    for path in (
        _app_root() / "app_integrations.json",
        _app_root().parent / "app_integrations.json",
    ):
        if path not in seen:
            seen.add(path)
            yield path


def _read_app_integration_entries() -> list[dict]:
    entries: list[dict] = []
    for path in _integration_config_paths():
        data = _safe_load_json(path)
        if not data:
            continue
        raw_apps = data.get("apps") if isinstance(data.get("apps"), list) else []
        for item in raw_apps:
            if isinstance(item, dict):
                app = dict(item)
                app["_source_config"] = str(path)
                entries.append(app)
    return entries


def _listify(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return [str(value).strip()] if str(value).strip() else []


def _infer_capabilities(name: str, title: str, path: Path, manifest: dict) -> list[str]:
    caps = {
        c.lower()
        for c in (
            _listify(manifest.get("capabilities"))
            + _listify(manifest.get("agent_capabilities"))
            + _listify(manifest.get("tools"))
        )
    }
    text = " ".join([name, title, path.name, str(manifest.get("start") or "")]).lower()
    rules = [
        (("braveauto", "browser auto"), ["browser", "web", "automation", "n8n", "workflow", "login"]),
        (("brave", "chrome", "browser"), ["browser", "web", "login"]),
        (("n8n", "workflow", "webhook"), ["n8n", "workflow", "automation", "webhook"]),
        (("tts", "speech", "voice", "speaker"), ["tts", "speech", "voice", "audio"]),
        (("audio", "music", "sound"), ["audio", "media"]),
        (("image", "comfy", "stable diffusion"), ["image", "media", "generation"]),
        (("video", "ffmpeg"), ["video", "media"]),
        (("omni", "psychedelia", "studio"), ["image", "video", "audio", "media", "generation"]),
        (("tq server", "tq_server"), ["llm", "models", "coding", "orchestration"]),
        (("wordpress", "blog"), ["wordpress", "cms", "publishing"]),
    ]
    for needles, adds in rules:
        if any(needle in text for needle in needles):
            caps.update(adds)
    caps.add("app")
    return sorted(caps)


def _service_urls(manifest: dict) -> tuple[str, str]:
    explicit_base = bool(manifest.get("base_url") or manifest.get("api_url") or manifest.get("url"))
    explicit_ui = bool(manifest.get("ui_url"))
    base = _normalize_url(
        manifest.get("base_url")
        or manifest.get("api_url")
        or manifest.get("url")
    )
    ui = _normalize_url(manifest.get("ui_url"))
    port = manifest.get("port")
    if not ui and port:
        ui = f"http://127.0.0.1:{int(port)}"
    control_port = manifest.get("control_port") or manifest.get("api_port")
    if not base and control_port:
        base = f"http://127.0.0.1:{int(control_port)}"
    name = str(manifest.get("name") or "").lower().replace(" ", "")
    if not base and name == "braveauto" and port:
        base = f"http://127.0.0.1:{int(port) + 1}"
    if not base:
        base = ui
    live_base, live_ui = _live_registry_urls(manifest)
    if live_base and not explicit_base:
        base = live_base
    if live_ui and not explicit_ui:
        ui = live_ui
    base = _prefer_wsl_host_for_loopback(base)
    ui = _prefer_wsl_host_for_loopback(ui)
    return base, ui


def _registry_dirs() -> Iterable[Path]:
    seen: set[Path] = set()
    explicit: list[Path] = []
    for raw in os.environ.get("TQ_APPHUB_REGISTRY", "").split(os.pathsep):
        if raw.strip():
            path = _win_path_to_current_os(raw.strip()).expanduser()
            explicit.append(path)
    if explicit:
        for path in explicit:
            if path not in seen:
                seen.add(path)
                yield path
        return
    local = os.environ.get("LOCALAPPDATA")
    if local:
        path = _win_path_to_current_os(local) / "AppHub" / "registry"
        if path not in seen:
            seen.add(path)
            yield path
    profile = os.environ.get("USERPROFILE")
    if profile:
        path = _win_path_to_current_os(profile) / "AppData" / "Local" / "AppHub" / "registry"
        if path not in seen:
            seen.add(path)
            yield path
    if os.name != "nt":
        xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(xdg) / "AppHub" / "registry"
        if path not in seen:
            seen.add(path)
            yield path
        users_root = Path("/mnt/c/Users")
        candidates = []
        for username in (os.environ.get("USERNAME"), os.environ.get("USER")):
            if username:
                candidates.append(users_root / username)
        try:
            candidates.extend(child for child in users_root.iterdir() if child.is_dir())
        except OSError:
            pass
        for user_dir in candidates:
            path = user_dir / "AppData" / "Local" / "AppHub" / "registry"
            if path not in seen:
                seen.add(path)
                yield path


def _known_wsl_hosts() -> list[str]:
    hosts = []
    for raw in os.environ.get("TQ_MEDIA_MESH_WSL_HOSTS", "").split(","):
        host = raw.strip()
        if host and host not in ("127.0.0.1", "localhost", "::1"):
            hosts.append(host)
    for directory in _registry_dirs():
        try:
            entries = list(directory.glob("*.json"))
        except OSError:
            entries = []
        for path in entries:
            data = _safe_load_json(path)
            endpoints = data.get("endpoints") if isinstance(data.get("endpoints"), dict) else {}
            for value in endpoints.values():
                parsed = urllib.parse.urlsplit(str(value or ""))
                host = parsed.hostname or ""
                if host and host not in ("127.0.0.1", "localhost", "::1"):
                    hosts.append(host)
    try:
        from tools import braveauto_tools

        base, _source = braveauto_tools._discover_braveauto_base_url()
        parsed = urllib.parse.urlsplit(base)
        if parsed.hostname and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            hosts.append(parsed.hostname)
    except Exception:
        pass
    return hosts


def _prefer_wsl_host_for_loopback(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if os.name == "nt" and os.environ.get("TQ_APP_DISCOVERY_PREFER_WSL_HOSTS", "").strip() != "1":
        return url
    if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return url
    hosts = _known_wsl_hosts()
    if not hosts:
        return url
    netloc = hosts[0]
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def _registry_name_candidates(manifest: dict) -> set[str]:
    name = str(manifest.get("name") or "")
    path = str(manifest.get("path") or "")
    text = f"{name} {path}".lower()
    candidates = {
        name.lower().replace(" ", "_").replace("-", "_"),
        name.lower().replace(" ", "-").replace("_", "-"),
    }
    if "tts" in text:
        candidates.add("tts_server")
    if "video" in text:
        candidates.add("video_maker_editor")
    if "omni" in text:
        candidates.add("omni_studio")
    if "braveauto" in text or "brave auto" in text:
        candidates.add("braveauto")
    return {c.strip("._-") for c in candidates if c.strip("._-")}


def _live_registry_entry(manifest: dict) -> tuple[dict, str]:
    candidates = _registry_name_candidates(manifest)
    for directory in _registry_dirs():
        for name in candidates:
            path = directory / f"{name}.json"
            data = _safe_load_json(path)
            if data:
                return data, str(path)
    return {}, ""


def _live_registry_urls(manifest: dict) -> tuple[str, str]:
    data, _source = _live_registry_entry(manifest)
    endpoints = data.get("endpoints") if isinstance(data.get("endpoints"), dict) else {}
    api = ""
    ui = ""
    text = f"{manifest.get('name') or ''} {manifest.get('path') or ''}".lower()
    if os.name == "nt":
        if "omni" in text:
            api_keys = ("api", "bridge", "localhost_api", "gateway", "wsl_api", "wsl_gateway")
        elif "video" in text:
            api_keys = ("localhost_api", "api", "gateway", "wsl_api")
        else:
            api_keys = ("api", "gateway", "localhost_api", "wsl_api", "wsl_gateway")
        ui_keys = ("web", "localhost_web", "ui", "wsl_web")
    else:
        api_keys = ("wsl_api", "api", "wsl_gateway", "gateway")
        ui_keys = ("wsl_web", "web")
    for key in api_keys:
        api = _normalize_url(endpoints.get(key))
        if api:
            api = _prefer_wsl_host_for_loopback(api)
            break
    for key in ui_keys:
        ui = _normalize_url(endpoints.get(key))
        if ui:
            ui = _prefer_wsl_host_for_loopback(ui)
            break
    if api or ui:
        return api, ui
    return "", ""


def _registry_entry_to_manifest(data: dict, source: str) -> dict:
    endpoints = data.get("endpoints") if isinstance(data.get("endpoints"), dict) else {}
    base = ""
    ui = ""
    name_text = f"{data.get('name') or Path(source).stem} {data.get('app_dir') or ''}".lower()
    if os.name == "nt":
        if "omni" in name_text:
            api_keys = ("api", "bridge", "localhost_api", "gateway", "wsl_api", "wsl_gateway")
        elif "video" in name_text:
            api_keys = ("localhost_api", "api", "gateway", "wsl_api")
        else:
            api_keys = ("api", "gateway", "localhost_api", "wsl_api", "wsl_gateway")
        ui_keys = ("web", "localhost_web", "ui", "wsl_web", "wsl_gateway_web", "gateway_web")
    else:
        api_keys = ("wsl_api", "api", "wsl_gateway", "gateway")
        ui_keys = ("wsl_web", "web", "wsl_gateway_web", "gateway_web")
    for key in api_keys:
        base = _normalize_url(endpoints.get(key))
        if base:
            base = _prefer_wsl_host_for_loopback(base)
            break
    for key in ui_keys:
        ui = _normalize_url(endpoints.get(key))
        if ui:
            ui = _prefer_wsl_host_for_loopback(ui)
            break
    extra = data.get("extra") if isinstance(data.get("extra"), dict) else {}
    name = str(data.get("name") or Path(source).stem).strip()
    title = str(data.get("title") or name.replace("_", " ").title()).strip()
    return {
        "name": name,
        "title": title,
        "path": data.get("app_dir") or name,
        "base_url": base,
        "ui_url": ui,
        "capabilities": extra.get("capabilities") or data.get("capabilities") or [],
        "_source_config": f"registry:{source}",
    }


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if _SECRET_KEY_RE.search(str(key)):
                out[key] = "<redacted>" if item else item
            else:
                out[key] = _redact(item)
        return out
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _auth_headers(manifest: dict) -> dict[str, str]:
    data, _source = _live_registry_entry(manifest)
    auth = data.get("auth") if isinstance(data.get("auth"), dict) else {}
    header = str(auth.get("header") or "").strip()
    token = str(auth.get("token") or "").strip()
    if header and token:
        return {header: token}
    return {}


def _probe_status(base_url: str, timeout_s: float = 0.5) -> dict:
    base = _normalize_url(base_url)
    if not base:
        return {"reachable": False, "error": "no base_url"}
    auth_challenge: dict | None = None
    for suffix in (
        "/health",
        "/api/live",
        "/api/v1/status",
        "/api/status",
        "/api/health",
        "/api/setup/status",
        "/api/session",
    ):
        try:
            req = urllib.request.Request(
                base + suffix,
                headers={"Accept": "application/json", "User-Agent": "TQ-AppDiscovery/1"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                status = resp.status
                if status in (401, 403):
                    auth_challenge = {"reachable": True, "url": base + suffix, "status": status}
                    continue
                if status == 404:
                    continue
                return {"reachable": True, "url": base + suffix, "status": status}
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                auth_challenge = {"reachable": True, "url": base + suffix, "status": exc.code}
                continue
            if exc.code == 404:
                continue
            return {"reachable": True, "url": base + suffix, "status": exc.code}
        except TimeoutError as exc:
            return {"reachable": False, "url": base + suffix, "error": str(exc)}
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", None)
            if isinstance(reason, TimeoutError):
                return {"reachable": False, "url": base + suffix, "error": str(exc)}
            continue
        except (OSError, ValueError):
            continue
    if auth_challenge:
        auth_challenge["auth_required"] = True
        return auth_challenge
    return {"reachable": False, "error": "no health endpoint answered"}


def _probe_capabilities(base_url: str, manifest: dict, timeout_s: float = 2.0) -> dict:
    base = _normalize_url(base_url)
    if not base:
        return {"available": False, "error": "no base_url"}
    headers = {
        "Accept": "application/json",
        "User-Agent": "TQ-AppDiscovery/1",
    }
    headers.update(_auth_headers(manifest))
    try:
        req = urllib.request.Request(
            base + "/api/capabilities",
            headers=headers,
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read(256 * 1024).decode("utf-8", errors="replace")
            data = json.loads(raw)
            if not isinstance(data, dict):
                return {"available": False, "url": base + "/api/capabilities", "status": resp.status, "error": "non-object JSON"}
            return {
                "available": True,
                "url": base + "/api/capabilities",
                "status": resp.status,
                "data": _redact(data),
            }
    except urllib.error.HTTPError as exc:
        return {"available": False, "url": base + "/api/capabilities", "status": exc.code}
    except (OSError, urllib.error.URLError, ValueError, json.JSONDecodeError) as exc:
        return {"available": False, "url": base + "/api/capabilities", "error": str(exc)}


def _app_from_manifest(
    path: Path,
    manifest: dict,
    probe: bool = False,
    include_contracts: bool = False,
) -> dict | None:
    if not manifest:
        return None
    name = str(manifest.get("name") or path.name).strip() or path.name
    title = str(manifest.get("title") or name).strip()
    base_url, ui_url = _service_urls(manifest)
    port = _port_from_url(base_url) or manifest.get("port")
    app = {
        "name": name,
        "title": title,
        "path": str(path),
        "manifest": str(path / "app.json") if (path / "app.json").exists() else "",
        "source_config": manifest.get("_source_config", ""),
        "port": port,
        "base_url": base_url,
        "ui_url": ui_url,
        "distro": manifest.get("distro"),
        "capabilities": _infer_capabilities(name, title, path, manifest),
    }
    if probe:
        app["status"] = _probe_status(base_url)
    if include_contracts:
        app["contract"] = _probe_capabilities(base_url, manifest)
    return app


def _discover_apps(probe: bool = False, include_contracts: bool = False) -> list[dict]:
    apps: list[dict] = []
    seen_paths: set[Path] = set()
    seen_bases: set[str] = set()
    for entry in _read_app_integration_entries():
        raw_path = entry.get("path") or entry.get("dir") or entry.get("root")
        path = (
            _win_path_to_current_os(str(raw_path)).expanduser()
            if raw_path
            else Path(str(entry.get("name") or "external-app"))
        )
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        manifest = _safe_load_json(path / "app.json") if path.is_dir() else {}
        merged = {**manifest, **entry}
        app = _app_from_manifest(path, merged, probe=probe, include_contracts=include_contracts)
        if app:
            apps.append(app)
            seen_paths.add(resolved)
            if app.get("base_url"):
                seen_bases.add(str(app.get("base_url")))
    for path in _iter_app_dirs():
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in seen_paths:
            continue
        manifest_path = path / "app.json"
        manifest = _safe_load_json(manifest_path)
        app = _app_from_manifest(path, manifest, probe=probe, include_contracts=include_contracts)
        if app:
            apps.append(app)
            seen_paths.add(resolved)
            if app.get("base_url"):
                seen_bases.add(str(app.get("base_url")))
    for directory in _registry_dirs():
        try:
            registry_files = sorted(directory.glob("*.json"))
        except OSError:
            registry_files = []
        for registry_path in registry_files:
            data = _safe_load_json(registry_path)
            if not data:
                continue
            manifest = _registry_entry_to_manifest(data, str(registry_path))
            raw_path = manifest.get("path") or manifest.get("name") or registry_path.stem
            path = _win_path_to_current_os(str(raw_path)).expanduser()
            try:
                resolved = path.resolve()
            except OSError:
                resolved = path
            base_url, _ui_url = _service_urls(manifest)
            if resolved in seen_paths or (base_url and base_url in seen_bases):
                continue
            app = _app_from_manifest(path, manifest, probe=probe, include_contracts=include_contracts)
            if app:
                apps.append(app)
                seen_paths.add(resolved)
                if app.get("base_url"):
                    seen_bases.add(str(app.get("base_url")))
    apps.sort(key=lambda item: str(item.get("name") or "").lower())
    return apps


def _task_requirements(task_description: str, required_capabilities: str) -> set[str]:
    required = {c.lower() for c in _listify(required_capabilities)}
    text = str(task_description or "").lower()
    rules = [
        (("browse", "website", "internet", "search", "login", "account"), "browser"),
        (("wordpress", "blog", "post", "cms"), "wordpress"),
        (("n8n", "workflow", "webhook", "automation"), "workflow"),
        (("tts", "voice", "speech", "narration", "read aloud"), "tts"),
        (("image", "picture", "thumbnail", "photo"), "image"),
        (("video", "movie", "clip"), "video"),
        (("audio", "music", "sound"), "audio"),
        (("model", "llm", "coder", "coding"), "llm"),
    ]
    for needles, cap in rules:
        if any(needle in text for needle in needles):
            required.add(cap)
    return required


@register_tool(
    "app_capabilities_list",
    "List sibling/local apps and the capabilities they advertise or imply "
    "(browser, n8n, media, TTS, WordPress, etc.). Read-only; does not launch apps.",
    category="apps",
)
def app_capabilities_list(probe: bool = False, include_contracts: bool = False) -> str:
    """List discovered sibling apps.

    probe: when true, try a short health request against each app.
    include_contracts: when true, also request each app's compact
        /api/capabilities contract when available.
    """
    return _json({
        "ok": True,
        "apps": _discover_apps(
            probe=bool(probe),
            include_contracts=bool(include_contracts),
        ),
    })


def _compact_app_entry(app: dict) -> dict:
    status = app.get("status") if isinstance(app.get("status"), dict) else {}
    return {
        "name": app.get("name") or app.get("title") or "unknown",
        "capabilities": list(app.get("capabilities") or [])[:12],
        "base_url": app.get("base_url") or "",
        "reachable": bool(status.get("reachable") or status.get("ok")),
    }


@register_tool(
    "app_mesh_summary",
    "Return one compact read-only snapshot of sibling app capabilities plus "
    "media mesh reachability. Use this before deeper app/media probing.",
    category="apps",
)
def app_mesh_summary(
    probe: bool = True,
    include_contracts: bool = False,
    timeout_s: float = 1.5,
) -> str:
    """Compact combined app/media status for orchestrators and sub-agents.

    This is intentionally a single-call summary. Small local models often burn
    step budget when asked to call app discovery and media mesh status
    separately; this tool gives them the route map first.
    """
    apps_payload = json.loads(app_capabilities_list(
        probe=bool(probe),
        include_contracts=bool(include_contracts),
    ))
    apps = apps_payload.get("apps") if isinstance(apps_payload, dict) else []
    if not isinstance(apps, list):
        apps = []

    media_summary: dict = {"ok": False, "error": "media mesh status unavailable"}
    try:
        from tools.media_mesh_tools import media_mesh_status

        media_payload = json.loads(media_mesh_status(
            probe=bool(probe),
            timeout_s=float(timeout_s),
            detail="summary",
        ))
        media_apps = media_payload.get("apps") if isinstance(media_payload, dict) else []
        media_summary = {
            "ok": bool(media_payload.get("ok")) if isinstance(media_payload, dict) else False,
            "app_count": len(media_apps) if isinstance(media_apps, list) else 0,
            "apps_ok": sum(
                1 for item in media_apps
                if isinstance(item, dict) and bool(item.get("ok"))
            ) if isinstance(media_apps, list) else 0,
            "apps": [
                {
                    "name": item.get("name") or item.get("app_type") or "unknown",
                    "ok": bool(item.get("ok")),
                }
                for item in (media_apps[:8] if isinstance(media_apps, list) else [])
                if isinstance(item, dict)
            ],
        }
    except Exception as exc:  # noqa: BLE001 - summary path must keep reporting
        media_summary = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    capability_counts: dict[str, int] = {}
    for app in apps:
        if not isinstance(app, dict):
            continue
        for cap in app.get("capabilities") or []:
            cap_s = str(cap)
            capability_counts[cap_s] = capability_counts.get(cap_s, 0) + 1

    return _json({
        "ok": True,
        "probe": bool(probe),
        "app_count": len(apps),
        "capability_counts": capability_counts,
        "apps": [
            _compact_app_entry(app)
            for app in apps[:10]
            if isinstance(app, dict)
        ],
        "media_mesh": media_summary,
        "recommended_next_tools": [
            "app_capabilities_list",
            "media_mesh_status",
            "media_mesh_production_readiness",
            "media_mesh_api_call",
        ],
    })


@register_tool(
    "app_capability_select",
    "Choose the best sibling/local app for a task based on capabilities. "
    "Read-only; returns a recommendation and does not call or launch the app.",
    category="apps",
)
def app_capability_select(
    task_description: str,
    required_capabilities: str = "",
    probe: bool = False,
) -> str:
    """Select an app for a task.

    required_capabilities: optional comma-separated capabilities to require.
    """
    required = _task_requirements(task_description, required_capabilities)
    apps = _discover_apps(probe=bool(probe))
    best = None
    best_score = -1
    for app in apps:
        caps = {str(c).lower() for c in app.get("capabilities") or []}
        score = 10 * len(required & caps)
        if required and required.issubset(caps):
            score += 25
        if probe and app.get("status", {}).get("reachable"):
            score += 3
        if score > best_score:
            best_score = score
            best = app
    return _json({
        "ok": True,
        "required_capabilities": sorted(required),
        "recommendation": best,
        "score": best_score,
    })
