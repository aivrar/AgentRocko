"""Provider contract helpers for Video Maker Editor LLM endpoints."""
from __future__ import annotations

import ipaddress
import copy
import hashlib
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import bridge_codex_provider
import bridge_grok_provider
from bridge_llm_json import parse_json_from_text, validate_json_schema
import bridge_llm_settings
import bridge_llm_credentials
from bridge_core import log


MODELS_ENDPOINT_KIND = "models"
CHAT_ENDPOINT_KIND = "chat"
HTTP_TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_RETRIES = 3
RETRY_STATUSES = {408, 429, 500, 502, 503, 504, 524}
MAX_MESSAGES = 64
MAX_MESSAGE_CHARS = 60000
MAX_STRUCTURED_RETRIES = 3
COMMON_CHAT_PARAMETERS = {
    "temperature", "max_tokens", "top_p", "seed", "response_format", "reasoning_effort",
}
ALLOWED_RESPONSE_FORMAT_MODES = {"auto", "json_schema", "json_object", "prompt_json", "off"}
JSON_VALUE_TYPES = (dict, list, str, int, float, bool, type(None))
STATUS_PROBE_TIMEOUT_SECONDS = 5.0
COMPATIBILITY_PROBE_TIMEOUT_SECONDS = 30.0
RUNTIME_CACHE_MAX = 64
_RUNTIME_STATUS_CACHE: dict[str, dict[str, Any]] = {}


class LlmProviderError(RuntimeError):
    """Base provider error for later network phases."""


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def join_url(base: str, tail: str) -> str:
    """Join an API base URL with a route, de-duplicating a repeated /v1."""
    base = str(base or "").strip().rstrip("/")
    tail = str(tail or "").strip()
    if not base:
        return tail
    if not tail:
        return base
    if not tail.startswith("/"):
        tail = "/" + tail
    if base.endswith("/v1") and tail.startswith("/v1/"):
        tail = tail[3:]
    elif base.endswith("/v1") and tail == "/v1":
        tail = ""
    return base + tail


def endpoint_path(provider: str, kind: str) -> str:
    meta = bridge_llm_settings.provider_meta(provider)
    if kind == MODELS_ENDPOINT_KIND:
        return str(meta.get("models_path") or "/v1/models")
    if kind == CHAT_ENDPOINT_KIND:
        return str(meta.get("chat_path") or "/v1/chat/completions")
    raise ValueError(f"unknown endpoint kind: {kind}")


def endpoint_url(profile: dict[str, Any], kind: str) -> str:
    normalized = bridge_llm_settings.normalize_profile(profile)
    return join_url(normalized["base_url"], endpoint_path(normalized["provider"], kind))


def redact_secret(value: Any) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "***"
    return text[:4] + "..." + text[-4:]


def redact_headers(headers: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(headers, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in headers.items():
        lowered = str(key).lower()
        if lowered in {"authorization", "proxy-authorization", "cookie", "set-cookie"}:
            out[str(key)] = redact_secret(value)
        else:
            out[str(key)] = value
    return out


def _redact_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return "<bad-url>"
    if not parsed.query:
        return urllib.parse.urlunsplit(parsed)
    pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    safe_pairs = []
    for key, value in pairs:
        if key.lower() in {"key", "api_key", "apikey", "token", "access_token"}:
            safe_pairs.append((key, "***"))
        else:
            safe_pairs.append((key, value))
    return urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(safe_pairs)))


def _redact_text(text: Any, secrets: list[str] | tuple[str, ...] = ()) -> str:
    out = str(text or "")
    for secret in secrets:
        value = str(secret or "")
        if value:
            out = out.replace(value, "***")
    return out


def _fingerprint(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _runtime_cache_key(profile: dict[str, Any]) -> str:
    return _fingerprint({
        "provider": profile.get("provider"),
        "base_url": profile.get("base_url"),
    })


def _is_loopback_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(ip.is_loopback)


def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_remote_url(url: str, *, allow_local: bool = False) -> tuple[bool, str]:
    try:
        parsed = urllib.parse.urlparse(str(url or ""))
    except ValueError:
        return False, "malformed URL"
    if parsed.scheme not in {"http", "https"}:
        return False, "URL must use http or https"
    if not parsed.hostname:
        return False, "URL is missing a host"
    host = parsed.hostname.strip("[]")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        return False, f"host lookup failed: {exc}"
    if not infos:
        return False, "host lookup returned no addresses"
    ips: set[ipaddress._BaseAddress] = set()
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        try:
            ips.add(ipaddress.ip_address(str(sockaddr[0])))
        except ValueError:
            return False, "host resolved to an invalid address"
    if not ips:
        return False, "host lookup returned no usable addresses"
    if all(_is_loopback_ip(ip) for ip in ips):
        return (True, "") if allow_local else (False, "loopback URLs require allow_local_url=true")
    blocked = [str(ip) for ip in ips if _is_blocked_ip(ip)]
    if blocked:
        return False, "host resolves to a private/link-local/reserved address"
    return True, ""


def _auth_headers(profile: dict[str, Any], api_key: str | None) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "VideoMakerEditor/0.1",
    }
    for key, value in (profile.get("extra_headers") or {}).items():
        if isinstance(key, str) and isinstance(value, str):
            headers[key] = value
    key_value = str(api_key or "").strip()
    if key_value:
        headers["Authorization"] = f"Bearer {key_value}"
    return headers


def _credential_from_ref(profile: dict[str, Any]) -> str:
    ref = str((profile or {}).get("credential_ref") or "").strip()
    if not ref.lower().startswith("env:"):
        return ""
    name = ref[4:].strip()
    if not name or len(name) > 80 or not all(ch.isalnum() or ch == "_" for ch in name):
        return ""
    return str(os.environ.get(name) or "")


def _credential_value(profile: dict[str, Any], api_key: str | None) -> str:
    key = str(api_key or "").strip()
    if key:
        return key
    session_key = bridge_llm_credentials.get_session_secret((profile or {}).get("id"))
    return session_key if session_key else _credential_from_ref(profile)


def _provider_requires_key(profile: dict[str, Any]) -> bool:
    meta = bridge_llm_settings.provider_meta(str(profile.get("provider") or ""))
    return bool(meta.get("requires_key"))


def _read_json_response(resp) -> Any:
    data = resp.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError(f"response exceeded {MAX_RESPONSE_BYTES} bytes")
    text = data.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"response was not JSON: {exc}") from exc


def _open_json(url: str, headers: dict[str, str], *, allow_local: bool,
               timeout: float = HTTP_TIMEOUT_SECONDS) -> Any:
    ok, reason = validate_remote_url(url, allow_local=allow_local)
    if not ok:
        raise ValueError(f"URL rejected: {reason}")
    opener = urllib.request.build_opener(NoRedirectHandler())
    req = urllib.request.Request(url, headers=headers, method="GET")
    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES):
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", None) or resp.getcode())
                if 300 <= status < 400:
                    raise ValueError(f"models endpoint returned redirect HTTP {status}")
                if status >= 400:
                    raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp.headers, None)
                return _read_json_response(resp)
        except urllib.error.HTTPError as exc:
            if 300 <= int(exc.code) < 400:
                raise ValueError(f"models endpoint returned redirect HTTP {exc.code}") from exc
            last_error = exc
            if int(exc.code) not in RETRY_STATUSES or attempt >= MAX_RETRIES - 1:
                body = ""
                try:
                    body = exc.read(2048).decode("utf-8", errors="replace")
                except Exception:
                    pass
                raise ValueError(f"HTTP {exc.code}: {body or exc.reason}") from exc
        except urllib.error.URLError as exc:
            last_error = exc
            if attempt >= MAX_RETRIES - 1:
                raise ValueError(f"network error: {exc.reason}") from exc
        if attempt < MAX_RETRIES - 1:
            time.sleep(min(0.25 * (2 ** attempt), 1.0))
    raise ValueError(str(last_error or "request failed"))


def _request_json(method: str, url: str, headers: dict[str, str], *, allow_local: bool,
                  timeout: float = HTTP_TIMEOUT_SECONDS, body: dict[str, Any] | None = None) -> Any:
    ok, reason = validate_remote_url(url, allow_local=allow_local)
    if not ok:
        raise ValueError(f"URL rejected: {reason}")
    opener = urllib.request.build_opener(NoRedirectHandler())
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = dict(headers)
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, headers=headers, data=data, method=method)
    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES):
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", None) or resp.getcode())
                if 300 <= status < 400:
                    raise ValueError(f"endpoint returned redirect HTTP {status}")
                if status >= 400:
                    raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp.headers, None)
                return _read_json_response(resp)
        except urllib.error.HTTPError as exc:
            if 300 <= int(exc.code) < 400:
                raise ValueError(f"endpoint returned redirect HTTP {exc.code}") from exc
            last_error = exc
            if int(exc.code) not in RETRY_STATUSES or attempt >= MAX_RETRIES - 1:
                body_text = ""
                try:
                    body_text = exc.read(4096).decode("utf-8", errors="replace")
                except Exception:
                    pass
                raise ValueError(f"HTTP {exc.code}: {body_text or exc.reason}") from exc
        except urllib.error.URLError as exc:
            last_error = exc
            if attempt >= MAX_RETRIES - 1:
                raise ValueError(f"network error: {exc.reason}") from exc
        if attempt < MAX_RETRIES - 1:
            time.sleep(min(0.25 * (2 ** attempt), 1.0))
    raise ValueError(str(last_error or "request failed"))


def normalize_model_entry(provider: str, raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    model_id = str(raw.get("id") or raw.get("key") or raw.get("name") or "").strip()
    if not model_id:
        return None
    architecture = raw.get("architecture") if isinstance(raw.get("architecture"), dict) else {}
    top_provider = raw.get("top_provider") if isinstance(raw.get("top_provider"), dict) else {}
    loaded_instances = raw.get("loaded_instances") if isinstance(raw.get("loaded_instances"), list) else []
    loaded_config = {}
    if loaded_instances and isinstance(loaded_instances[0], dict):
        loaded_config = loaded_instances[0].get("config") if isinstance(loaded_instances[0].get("config"), dict) else {}
    native_capabilities = raw.get("capabilities") if isinstance(raw.get("capabilities"), dict) else {}
    input_modalities = raw.get("input_modalities")
    output_modalities = raw.get("output_modalities")
    if not isinstance(input_modalities, list):
        input_modalities = architecture.get("input_modalities") if isinstance(architecture.get("input_modalities"), list) else []
    if not isinstance(output_modalities, list):
        output_modalities = architecture.get("output_modalities") if isinstance(architecture.get("output_modalities"), list) else []
    return {
        "id": model_id,
        "name": str(raw.get("display_name") or raw.get("name") or model_id),
        "provider": bridge_llm_settings.normalize_profile({"provider": provider})["provider"],
        "context_length": (
            raw.get("context_length")
            or loaded_config.get("context_length")
            or raw.get("context")
            or raw.get("max_context_length")
            or top_provider.get("context_length")
        ),
        "pricing": raw.get("pricing") if isinstance(raw.get("pricing"), dict) else None,
        "supported_parameters": (
            raw.get("supported_parameters")
            if isinstance(raw.get("supported_parameters"), list)
            else []
        ),
        "input_modalities": [str(item) for item in input_modalities[:16]],
        "output_modalities": [str(item) for item in output_modalities[:16]],
        "architecture": architecture,
        "top_provider": top_provider,
        "created": raw.get("created"),
        "description": str(raw.get("description") or "")[:1000],
        "loaded": bool(loaded_instances),
        "loaded_context_length": loaded_config.get("context_length"),
        "max_context_length": raw.get("max_context_length"),
        "quantization": raw.get("quantization") if isinstance(raw.get("quantization"), dict) else None,
        "native_capabilities": native_capabilities,
        "raw": raw,
    }


def normalize_models_payload(provider: str, payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        raw_models = payload
    elif isinstance(payload, dict):
        raw_models = payload.get("data")
        if not isinstance(raw_models, list):
            raw_models = payload.get("models")
    else:
        raw_models = None
    if not isinstance(raw_models, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_models:
        normalized = normalize_model_entry(provider, item)
        if not normalized or normalized["id"] in seen:
            continue
        seen.add(normalized["id"])
        out.append(normalized)
    return out


def _merge_model_metadata(primary: list[dict[str, Any]], enriched: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge optional native metadata without changing OpenAI-compatible discovery IDs."""
    by_id = {str(item.get("id") or ""): item for item in enriched if item.get("id")}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in primary:
        model_id = str(item.get("id") or "")
        extra = by_id.get(model_id)
        merged = copy.deepcopy(item)
        if extra:
            for key in (
                "name", "context_length", "loaded", "loaded_context_length",
                "max_context_length", "quantization", "native_capabilities",
            ):
                if extra.get(key) not in (None, "", [], {}):
                    merged[key] = copy.deepcopy(extra[key])
        out.append(merged)
        seen.add(model_id)
    for item in enriched:
        model_id = str(item.get("id") or "")
        if model_id and model_id not in seen:
            out.append(copy.deepcopy(item))
            seen.add(model_id)
    return out


def _normalize_tq_fleet_models(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    endpoints = payload.get("endpoints")
    if not isinstance(endpoints, list):
        endpoints = payload.get("models")
    if not isinstance(endpoints, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in endpoints:
        if not isinstance(item, dict):
            continue
        model = str(item.get("model") or item.get("id") or item.get("name") or "").strip()
        service = str(item.get("service") or "").strip()
        port = item.get("port")
        model_id = model or service or (f"fleet-{port}" if port not in (None, "") else "")
        if not model_id:
            continue
        unique_id = model_id
        if unique_id in seen and service:
            unique_id = f"{model_id} ({service})"
        if unique_id in seen:
            suffix = 2
            while f"{unique_id} #{suffix}" in seen:
                suffix += 1
            unique_id = f"{unique_id} #{suffix}"
        seen.add(unique_id)
        out.append({
            "id": unique_id,
            "name": model or unique_id,
            "provider": "tq_server",
            "context_length": item.get("context_length") or item.get("per_slot_context_length"),
            "supported_parameters": [],
            "service": service,
            "port": port,
            "status": item.get("status") or "",
            "capabilities": item.get("capabilities") if isinstance(item.get("capabilities"), list) else [],
            "raw": item,
        })
    return out


def tq_server_probe(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider="tq_server"))
    key = _credential_value(normalized, api_key)
    headers = _auth_headers(normalized, key)
    timeout = float(normalized.get("timeout_seconds") or HTTP_TIMEOUT_SECONDS)
    allow_local = bool(normalized.get("allow_local_url"))
    base = normalized["base_url"]
    result: dict[str, Any] = {
        "ok": False,
        "provider": "tq_server",
        "capabilities": {},
        "fleet": {},
        "models": [],
        "total": 0,
        "errors": [],
        "endpoint": {
            "base_url": _redact_url(base),
            "capabilities_path": "/api/capabilities",
            "models_path": "/api/fleet/list",
        },
        "credential_supplied": bool(key),
        "credential_ref": normalized.get("credential_ref", ""),
    }
    try:
        result["capabilities"] = _open_json(
            join_url(base, "/api/capabilities"),
            headers,
            allow_local=allow_local,
            timeout=timeout,
        )
    except Exception as exc:
        result["errors"].append("capabilities probe failed: " + _redact_text(exc, [key]))
    try:
        fleet = _open_json(
            join_url(base, "/api/fleet/list"),
            headers,
            allow_local=allow_local,
            timeout=timeout,
        )
        result["fleet"] = fleet if isinstance(fleet, dict) else {}
        models = _normalize_tq_fleet_models(fleet)
        result["models"] = models
        result["total"] = len(models)
    except Exception as exc:
        result["errors"].append("fleet discovery failed: " + _redact_text(exc, [key]))
    result["ok"] = not result["errors"]
    result["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    if result["errors"]:
        result["error"] = " | ".join(result["errors"])
    return result


def list_models(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(profile)
    provider = normalized["provider"]
    if provider == bridge_codex_provider.PROVIDER_ID:
        return bridge_codex_provider.list_models(normalized, api_key=api_key)
    if provider == bridge_grok_provider.PROVIDER_ID:
        return bridge_grok_provider.list_models(normalized, api_key=api_key)
    if provider == "tq_server":
        return tq_server_probe(normalized, api_key=api_key)
    url = endpoint_url(normalized, MODELS_ENDPOINT_KIND)
    key = _credential_value(normalized, api_key)
    if _provider_requires_key(normalized) and not key:
        return {
            "ok": False,
            "provider": provider,
            "models": [],
            "total": 0,
            "error": f"provider {provider} requires an API key",
            "elapsed_ms": 0,
        }
    headers = _auth_headers(normalized, key)
    try:
        payload = _open_json(
            url,
            headers,
            allow_local=bool(normalized.get("allow_local_url")),
            timeout=float(normalized.get("timeout_seconds") or HTTP_TIMEOUT_SECONDS),
        )
        models = normalize_models_payload(provider, payload)
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        safe_error = _redact_text(exc, [key])
        log.warning("AI model list failed provider=%s url=%s error=%s",
                    provider, _redact_url(url), safe_error)
        return {
            "ok": False,
            "provider": provider,
            "models": [],
            "total": 0,
            "error": safe_error,
            "elapsed_ms": elapsed,
        }
    metadata_source = "openai_compatible"
    metadata_warning = ""
    if provider == "lm_studio" and _is_safe_local_profile(normalized):
        native_url = join_url(_root_probe_base_url(normalized), "/api/v1/models")
        try:
            native_payload = _open_json(
                native_url,
                headers,
                allow_local=True,
                timeout=min(float(normalized.get("timeout_seconds") or HTTP_TIMEOUT_SECONDS), 8.0),
            )
            native_models = normalize_models_payload(provider, native_payload)
            if native_models:
                models = _merge_model_metadata(models, native_models)
                metadata_source = "lm_studio_native_v1"
        except Exception as exc:
            # Native v1 metadata is optional; older LM Studio versions still work
            # through the OpenAI-compatible list endpoint.
            metadata_warning = "LM Studio native model metadata unavailable: " + _redact_text(exc, [key])
    elapsed = int((time.perf_counter() - started) * 1000)
    result = {
        "ok": True,
        "provider": provider,
        "models": models,
        "total": len(models),
        "elapsed_ms": elapsed,
        "endpoint": {
            "base_url": _redact_url(normalized["base_url"]),
            "models_path": endpoint_path(provider, MODELS_ENDPOINT_KIND),
        },
        "metadata_source": metadata_source,
    }
    if metadata_warning:
        result["warnings"] = [metadata_warning]
    return result


def _status_timeout(profile: dict[str, Any]) -> float:
    try:
        value = float(profile.get("status_timeout_seconds") or profile.get("timeout_seconds") or STATUS_PROBE_TIMEOUT_SECONDS)
    except (TypeError, ValueError):
        value = STATUS_PROBE_TIMEOUT_SECONDS
    return max(0.5, min(value, 15.0))


def _request_json_once(url: str, headers: dict[str, str], *, allow_local: bool, timeout: float) -> Any:
    ok, reason = validate_remote_url(url, allow_local=allow_local)
    if not ok:
        raise ValueError(f"URL rejected: {reason}")
    req = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(NoRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        status = int(getattr(resp, "status", None) or resp.getcode())
        if 300 <= status < 400:
            raise ValueError(f"endpoint returned redirect HTTP {status}")
        if status >= 400:
            raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp.headers, None)
        return _read_json_response(resp)


def _classify_runtime_error(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if int(exc.code) in {401, 403}:
            return "auth_required"
        if int(exc.code) in {503, 504}:
            return "loading"
        return "error"
    reason = getattr(exc, "reason", None)
    text = str(reason if reason is not None else exc).lower()
    if "timed out" in text or "timeout" in text:
        return "unresponsive"
    if "connection refused" in text or "actively refused" in text or "winerror 10061" in text:
        return "offline"
    if "url rejected" in text:
        return "error"
    return "error"


def _is_safe_local_profile(profile: dict[str, Any]) -> bool:
    base = str(profile.get("base_url") or "")
    return bool(profile.get("allow_local_url")) or _is_loopback_candidate(base)


def _is_loopback_candidate(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(str(url or ""))
    except ValueError:
        return False
    host = (parsed.hostname or "").strip("[]").lower()
    return host in {"localhost", "127.0.0.1", "::1"} or host.startswith("127.")


def _props_paths(profile: dict[str, Any]) -> list[str]:
    provider = str(profile.get("provider") or "")
    if provider in {"lm_studio", "llama_cpp", "openai_compat"} and _is_safe_local_profile(profile):
        return ["/health", "/props"]
    return []


def _optional_runtime_paths(profile: dict[str, Any]) -> list[str]:
    provider = str(profile.get("provider") or "")
    if provider in {"lm_studio", "llama_cpp", "openai_compat"} and _is_safe_local_profile(profile):
        return ["/slots"]
    return []


def _root_probe_base_url(profile: dict[str, Any]) -> str:
    base = str(profile.get("base_url") or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    if parsed.path.rstrip("/").endswith("/v1"):
        path = parsed.path.rstrip("/")[:-3] or "/"
        return urllib.parse.urlunsplit(parsed._replace(path=path.rstrip("/"), query="", fragment="")).rstrip("/")
    return base


def _extract_props_capabilities(props: Any) -> dict[str, Any]:
    if not isinstance(props, dict):
        return {}
    default_generation = props.get("default_generation_settings")
    if not isinstance(default_generation, dict):
        default_generation = {}
    endpoint_props = props.get("endpoint_props")
    if not isinstance(endpoint_props, dict):
        endpoint_props = {}
    endpoint_slots = props.get("endpoint_slots")
    if not isinstance(endpoint_slots, list):
        endpoint_slots = []
    modalities = props.get("modalities") if isinstance(props.get("modalities"), dict) else {}
    n_ctx = (
        props.get("n_ctx")
        or default_generation.get("n_ctx")
        or default_generation.get("n_ctx_train")
        or endpoint_props.get("n_ctx")
    )
    return {
        "model_alias": props.get("model_alias") or props.get("model") or "",
        "model_path_present": bool(props.get("model_path")),
        "modalities": {
            "vision": bool(modalities.get("vision")),
            "audio": bool(modalities.get("audio")),
        },
        "total_slots": props.get("total_slots") or len(endpoint_slots) or None,
        "context_length": n_ctx,
        "is_sleeping": bool(props.get("is_sleeping")),
        "chat_template_caps": props.get("chat_template_caps") if isinstance(props.get("chat_template_caps"), dict) else {},
        "build_info": props.get("build_info") if isinstance(props.get("build_info"), str) else "",
    }


def _extract_slots_summary(slots: Any) -> dict[str, Any]:
    raw_slots = slots
    if isinstance(slots, dict):
        raw_slots = slots.get("slots") or slots.get("data") or slots.get("items")
    if not isinstance(raw_slots, list):
        return {}
    out: list[dict[str, Any]] = []
    for item in raw_slots[:32]:
        if not isinstance(item, dict):
            continue
        out.append({
            "id": item.get("id") or item.get("slot_id") or item.get("index"),
            "state": item.get("state") or item.get("status"),
            "model": item.get("model") or item.get("model_alias"),
            "n_ctx": item.get("n_ctx") or item.get("context_length"),
            "processing": item.get("processing"),
        })
    return {
        "count": len(out),
        "items": out,
    }


def _runtime_state(errors: list[dict[str, Any]], *, models_ok: bool, props_ok: bool, provider: str) -> str:
    if not errors:
        return "ready"
    states = {item.get("state") for item in errors}
    if models_ok or props_ok:
        return "degraded"
    for state in ("auth_required", "loading", "unresponsive", "offline"):
        if state in states:
            return state
    return "error"


def _update_runtime_cache(cache_key: str, fingerprint: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    previous = _RUNTIME_STATUS_CACHE.get(cache_key)
    _RUNTIME_STATUS_CACHE[cache_key] = {
        "fingerprint": fingerprint,
        "updated_at": now,
        "provider": payload.get("provider"),
        "base_url": payload.get("endpoint", {}).get("base_url"),
    }
    if len(_RUNTIME_STATUS_CACHE) > RUNTIME_CACHE_MAX:
        oldest = sorted(_RUNTIME_STATUS_CACHE.items(), key=lambda item: float(item[1].get("updated_at") or 0))
        for key, _value in oldest[:len(_RUNTIME_STATUS_CACHE) - RUNTIME_CACHE_MAX]:
            _RUNTIME_STATUS_CACHE.pop(key, None)
    return {
        "fingerprint": fingerprint,
        "previous_fingerprint": previous.get("fingerprint") if previous else "",
        "changed_since_last_probe": bool(previous and previous.get("fingerprint") != fingerprint),
        "updated_at": now,
    }


def runtime_status(profile: dict[str, Any], *, api_key: str | None = None,
                   previous_fingerprint: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    raw_profile = profile if isinstance(profile, dict) else {}
    normalized = bridge_llm_settings.normalize_profile(profile)
    if normalized["provider"] == bridge_codex_provider.PROVIDER_ID:
        return bridge_codex_provider.runtime_status(
            normalized,
            api_key=api_key,
            previous_fingerprint=previous_fingerprint,
        )
    if normalized["provider"] == bridge_grok_provider.PROVIDER_ID:
        return bridge_grok_provider.runtime_status(
            normalized,
            api_key=api_key,
            previous_fingerprint=previous_fingerprint,
        )
    if raw_profile.get("status_timeout_seconds") not in (None, ""):
        normalized["status_timeout_seconds"] = raw_profile.get("status_timeout_seconds")
    provider = normalized["provider"]
    key = _credential_value(normalized, api_key)
    timeout = _status_timeout(normalized)
    allow_local = bool(normalized.get("allow_local_url"))
    headers = _auth_headers(normalized, key)
    errors: list[dict[str, Any]] = []
    probes: dict[str, Any] = {}
    props_summary: dict[str, Any] = {}
    slots_summary: dict[str, Any] = {}
    models: list[dict[str, Any]] = []
    models_ok = False
    props_ok = False

    if _provider_requires_key(normalized) and not key:
        errors.append({"probe": "auth", "state": "auth_required", "error": f"provider {provider} requires an API key"})
    else:
        if provider == "tq_server":
            tq = tq_server_probe(normalized, api_key=api_key)
            probes["tq_server"] = tq
            models = tq.get("models") if isinstance(tq.get("models"), list) else []
            models_ok = bool(tq.get("ok"))
            if tq.get("errors"):
                for error in tq["errors"][:4]:
                    errors.append({"probe": "tq_server", "state": "error", "error": _redact_text(error, [key])})
        else:
            for path in _props_paths(normalized):
                url = join_url(_root_probe_base_url(normalized), path)
                try:
                    payload = _request_json_once(url, headers, allow_local=True, timeout=timeout)
                    probes[path] = payload if isinstance(payload, dict) else {"value": payload}
                    if path == "/props":
                        props_summary = _extract_props_capabilities(payload)
                        props_ok = True
                except Exception as exc:
                    state = _classify_runtime_error(exc)
                    errors.append({"probe": path, "state": state, "error": _redact_text(exc, [key])})
                    if state in {"auth_required", "loading"}:
                        break
            for path in _optional_runtime_paths(normalized):
                url = join_url(_root_probe_base_url(normalized), path)
                try:
                    payload = _request_json_once(url, headers, allow_local=True, timeout=timeout)
                    probes[path] = payload if isinstance(payload, dict) else {"value": payload}
                    if path == "/slots":
                        slots_summary = _extract_slots_summary(payload)
                except Exception as exc:
                    probes[path] = {
                        "available": False,
                        "state": _classify_runtime_error(exc),
                        "error": _redact_text(exc, [key]),
                    }
            models_url = endpoint_url(normalized, MODELS_ENDPOINT_KIND)
            try:
                payload = _request_json_once(models_url, headers, allow_local=allow_local, timeout=timeout)
                models = normalize_models_payload(provider, payload)
                probes["models"] = {"total": len(models)}
                models_ok = True
            except Exception as exc:
                state = _classify_runtime_error(exc)
                errors.append({"probe": "models", "state": state, "error": _redact_text(exc, [key])})

    model_ids = [item["id"] for item in models]
    selected_model = str(normalized.get("model") or "")
    selected_available = bool(selected_model and selected_model in set(model_ids))
    capability_payload = {
        "props": props_summary,
        "slots": slots_summary,
        "model_ids": model_ids,
        "model_count": len(model_ids),
        "selected_model": selected_model,
    }
    fingerprint = _fingerprint(capability_payload)
    cache_key = _runtime_cache_key(normalized)
    cache_info = _update_runtime_cache(cache_key, fingerprint, {
        "provider": provider,
        "endpoint": {"base_url": _redact_url(normalized["base_url"])},
    })
    if previous_fingerprint:
        cache_info["changed_since_previous_fingerprint"] = previous_fingerprint != fingerprint
    cache_info["invalidated"] = bool(
        cache_info.get("changed_since_last_probe")
        or cache_info.get("changed_since_previous_fingerprint")
    )
    elapsed = int((time.perf_counter() - started) * 1000)
    state = _runtime_state(errors, models_ok=models_ok, props_ok=props_ok, provider=provider)
    warnings: list[str] = []
    if state == "loading":
        warnings.append("endpoint is loading or reloading; retry after the model finishes loading")
    if selected_model and models_ok and not selected_available:
        warnings.append(f"selected model is not in the live model list: {selected_model}")
    live_alias = str(props_summary.get("model_alias") or "")
    if selected_model and live_alias and live_alias != selected_model:
        warnings.append(f"live model alias differs from selected model: {live_alias}")
    if cache_info.get("invalidated"):
        warnings.append("endpoint capability fingerprint changed since the previous probe")
    return {
        "ok": state in {"ready", "degraded"},
        "state": state,
        "provider": provider,
        "endpoint": {
            "base_url": _redact_url(normalized["base_url"]),
            "models_path": endpoint_path(provider, MODELS_ENDPOINT_KIND),
            "chat_path": endpoint_path(provider, CHAT_ENDPOINT_KIND),
            "props_paths": _props_paths(normalized),
            "optional_paths": _optional_runtime_paths(normalized),
        },
        "model": {
            "selected": selected_model,
            "selected_available": selected_available,
            "live_alias": props_summary.get("model_alias", ""),
            "ids": model_ids,
            "count": len(model_ids),
        },
        "capabilities": {
            "modalities": props_summary.get("modalities") or {},
            "context_length": props_summary.get("context_length"),
            "total_slots": props_summary.get("total_slots"),
            "slots": slots_summary,
            "structured_output": bridge_llm_settings.provider_meta(provider).get("supports_structured_output"),
            "model_supported_parameters": (
                models[0].get("supported_parameters") if len(models) == 1 else []
            ),
        },
        "models": models[:200],
        "probes": probes,
        "errors": errors,
        "warnings": warnings,
        "cache": cache_info,
        "elapsed_ms": elapsed,
        "credential_supplied": bool(key),
        "credential_ref": normalized.get("credential_ref", ""),
    }


def test_provider(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    normalized = bridge_llm_settings.normalize_profile(profile)
    if normalized["provider"] == bridge_codex_provider.PROVIDER_ID:
        return bridge_codex_provider.test_provider(normalized, api_key=api_key)
    if normalized["provider"] == bridge_grok_provider.PROVIDER_ID:
        return bridge_grok_provider.test_provider(normalized, api_key=api_key)
    result = list_models(profile, api_key=api_key)
    if result.get("ok"):
        result["message"] = f"listed {int(result.get('total') or 0)} model(s)"
    return result


def _safe_float(value: Any, lo: float, hi: float, default: float | None = None) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if not (lo <= n <= hi):
        n = max(lo, min(hi, n))
    return n


def _safe_int(value: Any, lo: int, hi: int, default: int | None = None) -> int | None:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _normalize_messages(raw: Any, *, prompt: Any = None) -> list[dict[str, str]]:
    if isinstance(raw, list):
        source = raw
    elif prompt is not None:
        source = [{"role": "user", "content": prompt}]
    else:
        source = []
    out: list[dict[str, str]] = []
    for item in source[:MAX_MESSAGES]:
        if isinstance(item, dict):
            role = str(item.get("role") or "user").strip().lower()
            content = item.get("content")
        else:
            role = "user"
            content = item
        if role not in {"system", "user", "assistant", "tool"}:
            role = "user"
        if isinstance(content, list):
            parts = []
            for part in content[:32]:
                if isinstance(part, dict) and part.get("type") == "text":
                    parts.append(str(part.get("text") or ""))
                elif isinstance(part, str):
                    parts.append(part)
            text = "\n".join(parts)
        else:
            text = str(content if content is not None else "")
        text = text.strip()
        if not text:
            continue
        out.append({"role": role, "content": text[:MAX_MESSAGE_CHARS]})
    return out


def _json_safe_params(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in raw.items():
        name = str(key or "").strip()
        if not name or name.lower() in {"api_key", "apikey", "authorization", "token", "bearer"}:
            continue
        if isinstance(value, JSON_VALUE_TYPES):
            out[name] = value
    return out


def _supported_parameters(options: dict[str, Any]) -> set[str] | None:
    raw = options.get("supported_parameters")
    if not isinstance(raw, list):
        raw = options.get("model_supported_parameters")
    if not isinstance(raw, list):
        return None
    out = {str(item).strip() for item in raw if str(item or "").strip()}
    return out or None


def _openrouter_provider_preferences(raw: Any) -> dict[str, Any]:
    """Allow only documented, bounded OpenRouter provider-routing preferences."""
    source = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    for key in ("order", "only", "ignore", "quantizations"):
        values = source.get(key)
        if not isinstance(values, list):
            continue
        clean: list[str] = []
        for value in values[:32]:
            text = str(value or "").strip()[:80]
            if text and all(ch.isalnum() or ch in "._/-" for ch in text) and text not in clean:
                clean.append(text)
            if len(clean) >= 16:
                break
        if clean:
            out[key] = clean
    for key in ("allow_fallbacks", "require_parameters", "zdr", "enforce_distillable_text"):
        if isinstance(source.get(key), bool):
            out[key] = source[key]
    data_collection = str(source.get("data_collection") or "").strip().lower()
    if data_collection in {"allow", "deny"}:
        out["data_collection"] = data_collection
    sort = str(source.get("sort") or "").strip().lower()
    if sort in {"price", "throughput", "latency"}:
        out["sort"] = sort
    return out


def _sanitize_chat_options(profile: dict[str, Any], options: Any) -> dict[str, Any]:
    raw = dict(profile.get("params") or {})
    if isinstance(options, dict):
        raw.update(_json_safe_params(options))
    supported = _supported_parameters(raw)
    allowed = supported or COMMON_CHAT_PARAMETERS
    out: dict[str, Any] = {}
    if "temperature" in allowed and "temperature" in raw:
        value = _safe_float(raw.get("temperature"), 0.0, 2.0)
        if value is not None:
            out["temperature"] = value
    if "top_p" in allowed and "top_p" in raw:
        value = _safe_float(raw.get("top_p"), 0.0, 1.0)
        if value is not None:
            out["top_p"] = value
    if "max_tokens" in allowed:
        value = raw.get("max_tokens", raw.get("max_completion_tokens"))
        value = _safe_int(value, 1, 200000)
        if value is not None:
            out["max_tokens"] = value
    if "seed" in allowed and "seed" in raw:
        value = _safe_int(raw.get("seed"), 0, 2_147_483_647)
        if value is not None:
            out["seed"] = value
    if "reasoning_effort" in allowed and "reasoning_effort" in raw:
        effort = str(raw.get("reasoning_effort") or "").strip().lower()
        if effort in {"none", "minimal", "low", "medium", "high", "xhigh"}:
            out["reasoning_effort"] = effort
    response_format = raw.get("response_format")
    if "response_format" in allowed and isinstance(response_format, dict):
        out["response_format"] = response_format
    if str(profile.get("provider") or "") == "openrouter":
        preferences = _openrouter_provider_preferences(raw.get("provider"))
        if preferences:
            out["provider"] = preferences
    return out


def _response_format(mode: str, schema: dict[str, Any] | None = None) -> dict[str, Any] | None:
    selected = str(mode or "auto").strip().lower()
    if selected not in ALLOWED_RESPONSE_FORMAT_MODES:
        selected = "auto"
    if selected == "off" or selected == "prompt_json":
        return None
    if schema and selected in {"auto", "json_schema"}:
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "video_maker_structured_response",
                "schema": schema,
                "strict": True,
            },
        }
    if selected in {"auto", "json_object"}:
        return {"type": "json_object"}
    return None


def _extract_chat_text(payload: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(payload, dict):
        return "", {}
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return "", {}
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text") or ""))
            elif isinstance(part, str):
                parts.append(part)
        text = "\n".join(parts)
    else:
        text = str(content if content is not None else "")
    return text, first


def chat_completion(profile: dict[str, Any], messages: list[dict[str, Any]] | None = None, *,
                    prompt: str | None = None, options: dict[str, Any] | None = None,
                    api_key: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(profile)
    provider = normalized["provider"]
    if provider == bridge_codex_provider.PROVIDER_ID:
        return bridge_codex_provider.chat_completion(
            normalized,
            messages,
            prompt=prompt,
            options=options,
            api_key=api_key,
        )
    if provider == bridge_grok_provider.PROVIDER_ID:
        return bridge_grok_provider.chat_completion(
            normalized,
            messages,
            prompt=prompt,
            options=options,
            api_key=api_key,
        )
    model = str((options or {}).get("model") or normalized.get("model") or "").strip()
    key = _credential_value(normalized, api_key)
    if _provider_requires_key(normalized) and not key:
        return {"ok": False, "status": 400, "provider": provider, "error": f"provider {provider} requires an API key"}
    if not model:
        return {"ok": False, "status": 400, "provider": provider, "error": "model is required"}
    clean_messages = _normalize_messages(messages, prompt=prompt)
    if not clean_messages:
        return {"ok": False, "status": 400, "provider": provider, "error": "at least one message or prompt is required"}
    url = endpoint_url(normalized, CHAT_ENDPOINT_KIND)
    headers = _auth_headers(normalized, key)
    payload = {
        "model": model,
        "messages": clean_messages,
    }
    payload.update(_sanitize_chat_options(normalized, options or {}))
    try:
        raw = _request_json(
            "POST",
            url,
            headers,
            allow_local=bool(normalized.get("allow_local_url")),
            timeout=float(normalized.get("timeout_seconds") or HTTP_TIMEOUT_SECONDS),
            body=payload,
        )
        text, choice = _extract_chat_text(raw)
        if not choice:
            raise ValueError("response missing choices[0].message")
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        safe_error = _redact_text(exc, [key])
        log.warning("AI chat failed provider=%s url=%s error=%s", provider, _redact_url(url), safe_error)
        return {
            "ok": False,
            "status": 502,
            "provider": provider,
            "model": model,
            "error": safe_error,
            "elapsed_ms": elapsed,
        }
    elapsed = int((time.perf_counter() - started) * 1000)
    return {
        "ok": True,
        "provider": provider,
        "model": model,
        "message": {"role": "assistant", "content": text},
        "text": text,
        "finish_reason": choice.get("finish_reason"),
        "usage": raw.get("usage") if isinstance(raw, dict) and isinstance(raw.get("usage"), dict) else {},
        "elapsed_ms": elapsed,
        "endpoint": {
            "base_url": _redact_url(normalized["base_url"]),
            "chat_path": endpoint_path(provider, CHAT_ENDPOINT_KIND),
        },
    }


def _structured_messages(messages: list[dict[str, str]], schema: dict[str, Any],
                         previous_error: str = "") -> list[dict[str, str]]:
    instruction = (
        "Return only JSON that matches the provided JSON Schema. "
        "Do not include markdown, commentary, or code fences. "
        f"JSON Schema: {json.dumps(schema, ensure_ascii=False, sort_keys=True)}"
    )
    if previous_error:
        instruction += f"\nPrevious response failed validation: {previous_error}"
    system_parts = [instruction]
    non_system: list[dict[str, str]] = []
    for message in messages:
        role = str(message.get("role") or "user")
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        if role == "system":
            system_parts.append(content)
        else:
            non_system.append({"role": role, "content": content})
    return [{"role": "system", "content": "\n\n".join(system_parts)}, *non_system]


def structured_completion(profile: dict[str, Any], messages: list[dict[str, Any]] | None = None, *,
                          prompt: str | None = None, schema: dict[str, Any] | None = None,
                          options: dict[str, Any] | None = None, api_key: str | None = None) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {"ok": False, "status": 400, "error": "schema must be a JSON object"}
    clean_messages = _normalize_messages(messages, prompt=prompt)
    if not clean_messages:
        return {"ok": False, "status": 400, "error": "at least one message or prompt is required"}
    normalized = bridge_llm_settings.normalize_profile(profile)
    if normalized["provider"] == bridge_codex_provider.PROVIDER_ID:
        return bridge_codex_provider.structured_completion(
            normalized,
            clean_messages,
            schema=schema,
            options=options,
            api_key=api_key,
        )
    if normalized["provider"] == bridge_grok_provider.PROVIDER_ID:
        return bridge_grok_provider.structured_completion(
            normalized,
            clean_messages,
            schema=schema,
            options=options,
            api_key=api_key,
        )
    opts = dict(options or {})
    structured_attempt_limit = _safe_int(
        opts.pop("_max_structured_attempts", MAX_STRUCTURED_RETRIES),
        1,
        MAX_STRUCTURED_RETRIES,
        MAX_STRUCTURED_RETRIES,
    ) or MAX_STRUCTURED_RETRIES
    mode = str(opts.get("response_format_mode") or normalized.get("structured_output_mode") or "auto").lower()
    if mode not in ALLOWED_RESPONSE_FORMAT_MODES:
        mode = "auto"
    if mode != "prompt_json":
        fmt = _response_format(mode, schema)
        if fmt is not None:
            opts["response_format"] = fmt
    last_error = ""
    attempts: list[dict[str, Any]] = []
    response_format_fallback_used = False
    for attempt in range(structured_attempt_limit):
        call_messages = _structured_messages(clean_messages, schema, last_error)
        result = chat_completion(
            normalized,
            call_messages,
            options=opts,
            api_key=api_key,
        )
        attempts.append({
            "ok": bool(result.get("ok")),
            "error": result.get("error", ""),
            "finish_reason": result.get("finish_reason"),
        })
        if not result.get("ok"):
            if (
                mode == "auto"
                and not response_format_fallback_used
                and "response_format" in opts
            ):
                response_format_fallback_used = True
                last_error = str(result.get("error") or "provider rejected response_format")
                opts = dict(opts)
                opts.pop("response_format", None)
                continue
            result["attempts"] = attempts
            return result
        parsed, parse_error = parse_json_from_text(str(result.get("text") or ""))
        if parse_error:
            attempts[-1]["parse_error"] = parse_error
            last_error = parse_error
            continue
        schema_errors = validate_json_schema(parsed, schema)
        if schema_errors:
            attempts[-1]["schema_errors"] = schema_errors[:5]
            last_error = "; ".join(schema_errors[:5])
            continue
        return {
            "ok": True,
            "provider": result.get("provider"),
            "model": result.get("model"),
            "json": parsed,
            "text": result.get("text") or "",
            "usage": result.get("usage") or {},
            "elapsed_ms": result.get("elapsed_ms") or 0,
            "attempts": attempts,
        }
    return {
        "ok": False,
        "status": 422,
        "provider": normalized.get("provider"),
        "model": normalized.get("model"),
        "error": last_error or "model did not return valid structured JSON",
        "attempts": attempts,
    }


def _resolve_probe_model(profile: dict[str, Any], api_key: str | None) -> tuple[str, list[str]]:
    model = str(profile.get("model") or "").strip()
    warnings: list[str] = []
    if model:
        return model, warnings
    listed = list_models(profile, api_key=api_key)
    models = listed.get("models") if isinstance(listed.get("models"), list) else []
    if models:
        return str(models[0].get("id") or ""), warnings
    warnings.append(str(listed.get("error") or "no model selected and model list returned no models"))
    return "", warnings


def _structured_probe(profile: dict[str, Any], api_key: str | None, mode: str) -> dict[str, Any]:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["ok", "label"],
        "properties": {
            "ok": {"type": "boolean"},
            "label": {"type": "string"},
        },
    }
    result = structured_completion(
        profile,
        prompt='Return {"ok": true, "label": "structured_probe"} as JSON.',
        schema=schema,
        options={
            "response_format_mode": mode,
            "temperature": 0,
            "max_tokens": 80,
            "_max_structured_attempts": 1,
        },
        api_key=api_key,
    )
    return {
        "ok": bool(result.get("ok")),
        "mode": mode,
        "error": result.get("error", ""),
        "attempts": result.get("attempts", []),
        "json": result.get("json") if isinstance(result.get("json"), dict) else None,
        "usage_present": bool(result.get("usage")),
    }


def _tool_call_probe(profile: dict[str, Any], api_key: str | None, model: str) -> dict[str, Any]:
    normalized = bridge_llm_settings.normalize_profile(profile)
    provider = normalized["provider"]
    key = _credential_value(normalized, api_key)
    if _provider_requires_key(normalized) and not key:
        return {"ok": False, "supported": False, "error": f"provider {provider} requires an API key"}
    if not model:
        return {"ok": False, "supported": False, "error": "model is required"}
    headers = _auth_headers(normalized, key)
    body = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": (
                    "If tool calls are supported, call vme_noop_probe with "
                    "{\"ok\": true}. Do not perform any real action."
                ),
            },
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "vme_noop_probe",
                    "description": "A no-op compatibility probe. The app will not execute it.",
                    "parameters": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"ok": {"type": "boolean"}},
                    },
                },
            },
        ],
        "tool_choice": "auto",
        "max_tokens": 96,
        "temperature": 0,
    }
    started = time.perf_counter()
    try:
        raw = _request_json(
            "POST",
            endpoint_url(normalized, CHAT_ENDPOINT_KIND),
            headers,
            allow_local=bool(normalized.get("allow_local_url")),
            timeout=min(float(normalized.get("timeout_seconds") or COMPATIBILITY_PROBE_TIMEOUT_SECONDS), COMPATIBILITY_PROBE_TIMEOUT_SECONDS),
            body=body,
        )
    except Exception as exc:
        return {
            "ok": False,
            "supported": False,
            "error": _redact_text(exc, [key]),
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "tools_executed": False,
        }
    choices = raw.get("choices") if isinstance(raw, dict) else []
    first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    tool_calls = message.get("tool_calls")
    supported = isinstance(tool_calls, list) and bool(tool_calls)
    return {
        "ok": True,
        "supported": supported,
        "tool_calls_seen": len(tool_calls) if isinstance(tool_calls, list) else 0,
        "finish_reason": first.get("finish_reason"),
        "usage_present": bool(raw.get("usage")) if isinstance(raw, dict) else False,
        "timings_present": bool(raw.get("timings") or raw.get("timings_per_token")) if isinstance(raw, dict) else False,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "tools_executed": False,
    }


def compatibility_probe(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(profile)
    if normalized["provider"] == bridge_codex_provider.PROVIDER_ID:
        return bridge_codex_provider.compatibility_probe(normalized, api_key=api_key)
    if normalized["provider"] == bridge_grok_provider.PROVIDER_ID:
        return bridge_grok_provider.compatibility_probe(normalized, api_key=api_key)
    model, warnings = _resolve_probe_model(normalized, api_key)
    probe_profile = dict(normalized, model=model)
    probes: dict[str, Any] = {}
    if not model:
        return {
            "ok": False,
            "state": "model_required",
            "provider": normalized.get("provider"),
            "model": "",
            "warnings": warnings,
            "probes": probes,
            "support": {
                "json_schema": False,
                "json_object": False,
                "prompt_json": False,
                "tool_calls": False,
                "streaming": "not_tested",
                "usage": False,
                "timings": False,
            },
            "execution_policy": {"tools_executed": False, "mutations_allowed": False},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    for mode in ("json_schema", "json_object", "prompt_json"):
        probes[mode] = _structured_probe(probe_profile, api_key, mode)
    probes["tool_calls"] = _tool_call_probe(probe_profile, api_key, model)
    support = {
        "json_schema": bool(probes["json_schema"].get("ok")),
        "json_object": bool(probes["json_object"].get("ok")),
        "prompt_json": bool(probes["prompt_json"].get("ok")),
        "tool_calls": bool(probes["tool_calls"].get("supported")),
        "streaming": "not_tested",
        "usage": any(bool(probe.get("usage_present")) for probe in probes.values() if isinstance(probe, dict)),
        "timings": bool(probes["tool_calls"].get("timings_present")),
    }
    ok = support["json_schema"] or support["json_object"] or support["prompt_json"]
    return {
        "ok": ok,
        "state": "ready" if ok else "unsupported_or_error",
        "provider": normalized.get("provider"),
        "model": model,
        "warnings": warnings,
        "support": support,
        "probes": probes,
        "execution_policy": {
            "tools_executed": False,
            "mutations_allowed": False,
            "tool_probe_name": "vme_noop_probe",
        },
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def network_status() -> dict[str, Any]:
    return {
        "ready": True,
        "state": "chat_completions_ready",
        "message": "Model discovery and chat completion requests are available.",
    }
