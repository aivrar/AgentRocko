"""E-local Grok Build CLI provider.

Grok Build is a coding-agent harness, not the xAI Imagine media API.  This
adapter deliberately keeps those surfaces separate: subscription OAuth can be
used here, while image/video generation is implemented by ``bridge_ai_media``
and requires an xAI API credential.

Every mutable Grok path is redirected below ``DATA_DIR``.  The adapter never
falls back to a user-profile/PATH installation, never enables auto-update, and
runs unattended calls in a sterile prompt-only workspace with all tools denied.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import bridge_llm_credentials
import bridge_llm_settings
from bridge_core import DATA_DIR, SCRIPT_DIR
from bridge_llm_json import parse_json_from_text, validate_json_schema
from bridge_reliability import run_process


PROVIDER_ID = "grok_build"
DEFAULT_MODEL = "grok-build"
DOC_URL = "https://docs.x.ai/build/overview"
SOURCE_URL = "https://github.com/xai-org/grok-build"
MAX_INPUT_CHARS = 120_000
MAX_STRUCTURED_ATTEMPTS = 2
GROK_ROOT = DATA_DIR / "extensions" / "grok-build"
GROK_HOME = GROK_ROOT / "home"
GROK_RUN_DIR = DATA_DIR / "run" / "grok-build"
GROK_TASK_DIR = GROK_RUN_DIR / "workspace"
GROK_MANIFEST_PATH = GROK_ROOT / "manifest.json"
THREAD_STATE_PATH = DATA_DIR / "state" / "grok_build_threads.json"
THREAD_POLICY_VERSION = 2
MAX_THREAD_STATE_BYTES = 2 * 1024 * 1024
MANAGED_CONFIG = (
    "# Managed by Video Maker Editor. Manual extensions are intentionally disabled.\n"
    "[cli]\nauto_update = false\n\n[compat.cursor]\nmcps = false\n\n"
    "[compat.claude]\nmcps = false\n"
)
_THREAD_LOCK = threading.RLock()
_BINARY_MANIFEST_CACHE_LOCK = threading.RLock()
_BINARY_MANIFEST_CACHE: dict[tuple[str, int, int, str], dict[str, Any]] = {}


class GrokProviderError(RuntimeError):
    pass


def _safe_text(value: Any, default: str = "", limit: int = 1000) -> str:
    text = str(value if value is not None else default).strip()
    return (text or default)[:limit]


def _safe_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        parsed = default
    return max(lo, min(hi, parsed))


def _fingerprint(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _managed_path(path: Path) -> Path:
    resolved = path.resolve()
    if not _inside(resolved, Path(DATA_DIR)):
        raise GrokProviderError("Grok mutable paths must stay inside the E-local app data directory")
    return resolved


def _cli_identifier(value: Any, default: str, limit: int, pattern: str, label: str) -> str:
    text = _safe_text(value, default, limit)
    if not re.fullmatch(pattern, text):
        raise GrokProviderError(f"invalid Grok {label}")
    return text


def _allowed_roots() -> tuple[Path, ...]:
    return (Path(SCRIPT_DIR).resolve(), Path(DATA_DIR).resolve())


def _managed_candidates() -> list[Path]:
    suffix = ".exe" if os.name == "nt" else ""
    return [
        GROK_ROOT / "bin" / f"grok{suffix}",
        GROK_ROOT / "current" / f"grok{suffix}",
        Path(SCRIPT_DIR) / "runtime" / "grok" / f"grok{suffix}",
        Path(SCRIPT_DIR) / f"grok{suffix}",
    ]


def _manifest_path_for_binary(binary: Path) -> Path:
    if _inside(binary, GROK_ROOT):
        return GROK_MANIFEST_PATH
    return binary.with_name(binary.name + ".manifest.json")


def _verify_binary_manifest(binary: Path) -> tuple[bool, str, dict[str, Any]]:
    """Require an immutable manifest for every executable Grok candidate."""
    try:
        binary = binary.resolve(strict=True)
        binary_stat = binary.stat()
    except OSError as exc:
        return False, f"Grok binary could not be inspected: {exc}", {}
    if binary.is_symlink() or not binary.is_file():
        return False, "Grok binary must be a regular non-symlink file", {}
    manifest_path = _manifest_path_for_binary(binary)
    try:
        if manifest_path.is_symlink() or manifest_path.stat().st_size > 128 * 1024:
            raise OSError("manifest is a link or exceeds 128 KiB")
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False, f"Grok binary manifest is missing: {manifest_path}", {}
    except (OSError, ValueError, TypeError) as exc:
        return False, f"Grok binary manifest is invalid: {exc}", {}
    if not isinstance(raw, dict) or raw.get("schema") != "vme.grok-build-binary.v1":
        return False, "Grok binary manifest schema is invalid", {}
    relative = str(raw.get("binary") or "").strip().replace("/", os.sep)
    if not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        return False, "Grok binary manifest path is invalid", {}
    try:
        declared_binary = (manifest_path.parent / relative).resolve(strict=True)
    except OSError:
        return False, "Grok binary declared by its manifest does not exist", {}
    if declared_binary != binary:
        return False, "Grok binary does not match the executable declared by its manifest", {}
    try:
        expected_bytes = int(raw.get("bytes") or 0)
    except (TypeError, ValueError):
        expected_bytes = 0
    expected_hash = str(raw.get("sha256") or "").strip().lower()
    version = str(raw.get("version") or "").strip()
    if (
        expected_bytes <= 0
        or expected_bytes != binary_stat.st_size
        or not re.fullmatch(r"[0-9a-f]{64}", expected_hash)
        or not re.fullmatch(r"\d+\.\d+\.\d+(?:-\S+)?", version)
    ):
        return False, "Grok binary manifest size, hash, or version is invalid", {}
    cache_key = (str(binary), binary_stat.st_size, binary_stat.st_mtime_ns, expected_hash)
    with _BINARY_MANIFEST_CACHE_LOCK:
        cached = _BINARY_MANIFEST_CACHE.get(cache_key)
    if cached is None:
        digest = hashlib.sha256()
        try:
            with binary.open("rb") as handle:
                while True:
                    block = handle.read(1024 * 1024)
                    if not block:
                        break
                    digest.update(block)
        except OSError as exc:
            return False, f"Grok binary hash verification failed: {exc}", {}
        if digest.hexdigest() != expected_hash:
            return False, "Grok binary SHA-256 does not match its acquisition manifest", {}
        cached = {
            "version": version,
            "sha256": expected_hash,
            "bytes": expected_bytes,
            "platform": str(raw.get("platform") or ""),
            "source_url": str(raw.get("source_url") or ""),
            "authenticode_status": str(raw.get("authenticode_status") or ""),
            "manifest": str(manifest_path),
        }
        with _BINARY_MANIFEST_CACHE_LOCK:
            _BINARY_MANIFEST_CACHE.clear()
            _BINARY_MANIFEST_CACHE[cache_key] = cached
    return True, "", dict(cached)


def _resolve_binary(profile: dict[str, Any]) -> tuple[Path | None, str]:
    explicit = _safe_text(profile.get("grok_bin"), "", 500)
    candidates = [Path(explicit).expanduser()] if explicit else _managed_candidates()
    verification_errors: list[str] = []
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not any(_inside(resolved, root) for root in _allowed_roots()):
            if explicit:
                return None, "Grok binary must be inside the E-local application or data directory"
            continue
        if resolved.is_file():
            verified, verify_error, _manifest = _verify_binary_manifest(resolved)
            if verified:
                return resolved, ""
            verification_errors.append(verify_error)
            if explicit:
                return None, verify_error
    if explicit:
        return None, "configured Grok binary was not found"
    if verification_errors:
        return None, verification_errors[0]
    return None, (
        "Grok Build is not installed in the portable E-local extension directory. "
        f"Place the official binary at {_managed_candidates()[0]}."
    )


def _resolve_cwd(profile: dict[str, Any], options: dict[str, Any] | None = None) -> Path:
    source = options if isinstance(options, dict) else {}
    requested = _safe_text(source.get("cwd") or profile.get("cwd"), "", 500)
    candidate = Path(requested).expanduser() if requested else Path(SCRIPT_DIR)
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise GrokProviderError(f"invalid Grok working directory: {exc}") from exc
    if not resolved.is_dir():
        raise GrokProviderError("Grok working directory does not exist")
    if not any(_inside(resolved, root) for root in _allowed_roots()):
        raise GrokProviderError("Grok working directory must stay inside the E-local application or data directory")
    return resolved


def _credential_from_ref(profile: dict[str, Any]) -> str:
    ref = _safe_text(profile.get("credential_ref"), "", 96)
    if not ref.lower().startswith("env:"):
        return ""
    name = ref[4:].strip()
    if not name or not all(ch.isalnum() or ch == "_" for ch in name):
        return ""
    return _safe_text(os.environ.get(name), "", 32_768)


def _credential_value(profile: dict[str, Any], api_key: str | None) -> str:
    direct = _safe_text(api_key, "", 32_768)
    if direct:
        return direct
    session = bridge_llm_credentials.get_session_secret(profile.get("id"))
    return session or _credential_from_ref(profile)


def _portable_env(profile: dict[str, Any], api_key: str | None = None, *,
                  include_api_key: bool = True) -> dict[str, str]:
    paths = [GROK_HOME, GROK_RUN_DIR, GROK_TASK_DIR, GROK_TASK_DIR / ".git", GROK_HOME / "logs",
             GROK_HOME / "local-app-data", GROK_HOME / "app-data",
             GROK_HOME / "xdg-config", GROK_HOME / "xdg-cache", GROK_HOME / "xdg-data"]
    for path in paths:
        _managed_path(path)
        path.mkdir(parents=True, exist_ok=True)
    if not (GROK_TASK_DIR / ".git").is_dir() or (GROK_TASK_DIR / ".git").is_symlink():
        raise GrokProviderError("Grok task workspace Git boundary is not a local directory")
    unexpected = [item.name for item in GROK_TASK_DIR.iterdir() if item.name != ".git"]
    if unexpected:
        raise GrokProviderError("Grok task workspace contains unexpected files; refusing host context discovery")
    config_path = _managed_path(GROK_HOME / "config.toml")
    config_tmp = _managed_path(
        GROK_HOME / f".config.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    config_tmp.unlink(missing_ok=True)
    config_tmp.write_text(MANAGED_CONFIG, encoding="utf-8")
    os.replace(config_tmp, config_path)
    # Do not expose bridge/session credentials or arbitrary GROK_* overrides to
    # a third-party child.  Only immutable Windows process essentials survive.
    passthrough = (
        "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "OS",
        "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL",
        "PROCESSOR_REVISION", "NUMBER_OF_PROCESSORS", "LANG", "LC_ALL", "TZ",
    )
    env = {name: str(os.environ[name]) for name in passthrough if os.environ.get(name)}
    home = str(GROK_HOME.resolve())
    run_dir = str(GROK_RUN_DIR.resolve())
    system_root_raw = env.get("SystemRoot") or env.get("WINDIR") or ""
    search = [GROK_ROOT / "bin", GROK_ROOT / "current"]
    if system_root_raw:
        system_root = Path(system_root_raw)
        search.extend([system_root / "System32", system_root])
    env.update({
        "GROK_HOME": home,
        "GROK_LOG_FILE": str((GROK_HOME / "logs" / "vme.jsonl").resolve()),
        "GROK_DISABLE_AUTOUPDATER": "1",
        "HOME": home,
        "USERPROFILE": home,
        "LOCALAPPDATA": str((GROK_HOME / "local-app-data").resolve()),
        "APPDATA": str((GROK_HOME / "app-data").resolve()),
        "TEMP": run_dir,
        "TMP": run_dir,
        "TMPDIR": run_dir,
        "XDG_CONFIG_HOME": str((GROK_HOME / "xdg-config").resolve()),
        "XDG_CACHE_HOME": str((GROK_HOME / "xdg-cache").resolve()),
        "XDG_DATA_HOME": str((GROK_HOME / "xdg-data").resolve()),
        "PATH": os.pathsep.join(str(path.resolve()) for path in search),
        "NO_COLOR": "1",
        "RUST_LOG": "off",
        "GROK_CURSOR_MCPS_ENABLED": "false",
        "GROK_CLAUDE_MCPS_ENABLED": "false",
    })
    drive, tail = os.path.splitdrive(home)
    if drive:
        env["HOMEDRIVE"] = drive
        env["HOMEPATH"] = tail or "\\"
    key = _credential_value(profile, api_key) if include_api_key else ""
    if key:
        env["XAI_API_KEY"] = key
    else:
        env.pop("XAI_API_KEY", None)
    return env


def dependency_status(profile: dict[str, Any] | None = None) -> dict[str, Any]:
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=PROVIDER_ID))
    binary, error = _resolve_binary(normalized)
    manifest: dict[str, Any] = {}
    if binary:
        _verified, _verify_error, manifest = _verify_binary_manifest(binary)
    auth_file = GROK_HOME / "auth.json"
    return {
        "installed": binary is not None,
        "state": "installed" if binary else "missing_binary",
        "binary": str(binary) if binary else "",
        "managed": bool(binary),
        "acquisition_verified": bool(binary and manifest),
        "version": manifest.get("version", ""),
        "sha256": manifest.get("sha256", ""),
        "binary_bytes": manifest.get("bytes", 0),
        "binary_manifest": manifest.get("manifest", ""),
        "authenticode_status": manifest.get("authenticode_status", ""),
        "managed_root": str(GROK_ROOT),
        "home": str(GROK_HOME),
        "home_inside_data_dir": _inside(GROK_HOME, Path(DATA_DIR)),
        "task_workspace": str(GROK_TASK_DIR),
        "task_workspace_inside_data_dir": _inside(GROK_TASK_DIR, Path(DATA_DIR)),
        "cached_subscription_auth": auth_file.is_file(),
        "error": error,
        "install_hint": f"Copy the official Windows grok binary to {_managed_candidates()[0]}",
        "doc_url": DOC_URL,
        "source_url": SOURCE_URL,
        "automatic_updates": False,
        "path_fallback": False,
    }


def _thread_state() -> dict[str, Any]:
    try:
        if not _inside(THREAD_STATE_PATH, Path(DATA_DIR)) or THREAD_STATE_PATH.stat().st_size > MAX_THREAD_STATE_BYTES:
            raise OSError("thread state is outside its bound")
        raw = json.loads(THREAD_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raw = {}
    rows = raw.get("threads") if isinstance(raw, dict) else {}
    return {"schema": "vme.grok-build.threads", "version": 1, "threads": rows if isinstance(rows, dict) else {}}


def _thread_key(profile: dict[str, Any], cwd: Path, options: dict[str, Any]) -> str:
    return _fingerprint({
        "policy": THREAD_POLICY_VERSION,
        "model": options.get("model") or profile.get("model") or DEFAULT_MODEL,
        "cwd": str(cwd).lower(),
        "scope": options.get("thread_scope") or options.get("project_key") or str(cwd),
    })


def _remember_thread(key: str, session_id: str) -> None:
    if not key or not session_id:
        return
    with _THREAD_LOCK:
        state = _thread_state()
        rows = state.setdefault("threads", {})
        rows[key] = {"session_id": session_id[:200], "updated_at": int(time.time())}
        if len(rows) > 128:
            oldest = sorted(rows, key=lambda item: int((rows[item] or {}).get("updated_at") or 0))
            for item in oldest[:len(rows) - 128]:
                rows.pop(item, None)
        _managed_path(THREAD_STATE_PATH)
        THREAD_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = THREAD_STATE_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, THREAD_STATE_PATH)


def _stored_thread(key: str) -> str:
    with _THREAD_LOCK:
        row = (_thread_state().get("threads") or {}).get(key)
    return _safe_text(row.get("session_id"), "", 200) if isinstance(row, dict) else ""


def _messages_to_prompt(messages: list[dict[str, Any]] | None, prompt: str | None) -> str:
    if messages:
        parts = []
        for item in messages[:64]:
            if not isinstance(item, dict):
                continue
            role = _safe_text(item.get("role"), "user", 20).lower()
            content = item.get("content")
            if isinstance(content, list):
                text_parts = []
                for part in content[:32]:
                    if isinstance(part, dict) and part.get("type") == "text":
                        text_parts.append(str(part.get("text") or ""))
                    elif isinstance(part, str):
                        text_parts.append(part)
                content = "\n".join(text_parts)
            text = _safe_text(content, "", 60_000)
            if text:
                parts.append(f"{role.upper()}:\n{text}")
        return "\n\n".join(parts)[:MAX_INPUT_CHARS]
    return _safe_text(prompt, "", MAX_INPUT_CHARS)


def _usage(payload: dict[str, Any]) -> dict[str, Any]:
    raw = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    return {
        "input_tokens": raw.get("input_tokens"),
        "cached_input_tokens": raw.get("cache_read_input_tokens"),
        "output_tokens": raw.get("output_tokens"),
        "reasoning_tokens": raw.get("reasoning_tokens"),
        "total_tokens": raw.get("total_tokens"),
        "estimated_cost": payload.get("total_cost_usd"),
        "cost_ticks": payload.get("total_cost_usd_ticks"),
        "usage_is_incomplete": bool(payload.get("usage_is_incomplete")),
    }


def _run_turn(profile: dict[str, Any], messages: list[dict[str, Any]] | None = None, *,
              prompt: str | None = None, options: dict[str, Any] | None = None,
              api_key: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=PROVIDER_ID))
    dependency = dependency_status(normalized)
    if not dependency.get("installed"):
        return {"ok": False, "status": 503, "provider": PROVIDER_ID, "state": "missing_binary",
                "error": dependency.get("error"), "dependency": dependency, "elapsed_ms": 0}
    input_text = _messages_to_prompt(messages, prompt)
    if not input_text:
        return {"ok": False, "status": 400, "provider": PROVIDER_ID,
                "error": "at least one message or prompt is required"}
    opts = dict(options) if isinstance(options, dict) else {}
    cancel_event = opts.pop("_cancel_event", None)
    if cancel_event is not None and not hasattr(cancel_event, "is_set"):
        cancel_event = None
    try:
        cwd = _resolve_cwd(normalized, opts)
        model = _cli_identifier(
            opts.get("model") or normalized.get("model"), DEFAULT_MODEL, 160,
            r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,159}", "model",
        )
    except Exception as exc:
        return {"ok": False, "status": 400, "provider": PROVIDER_ID, "error": str(exc)}
    binary = Path(str(dependency["binary"]))
    thread_key = _thread_key(normalized, cwd, opts)
    thread_mode = _safe_text(normalized.get("thread_mode"), "new_per_request", 80)
    resume_id = _safe_text(opts.get("thread_id") or opts.get("grok_session_id"), "", 200)
    if not resume_id and thread_mode == "resume_project":
        resume_id = _stored_thread(thread_key)
    if resume_id:
        try:
            resume_id = _cli_identifier(
                resume_id, "", 200, r"[A-Za-z0-9][A-Za-z0-9_-]{0,199}", "session ID",
            )
        except GrokProviderError as exc:
            return {"ok": False, "status": 400, "provider": PROVIDER_ID, "error": str(exc)}
    GROK_TASK_DIR.mkdir(parents=True, exist_ok=True)
    command = [
        str(binary), "--no-auto-update", "-p", "User request:\n" + input_text,
        "--model", model, "--cwd", str(GROK_TASK_DIR), "--output-format", "json",
        "--max-turns", str(_safe_int(opts.get("max_turns"), 8, 1, 32)),
        "--tools", "todo_write",
        "--disallowed-tools", "Agent,run_terminal_cmd,search_replace,read_file,grep,list_dir,web_search,web_fetch",
        "--deny", "*", "--no-subagents", "--no-memory", "--disable-web-search", "--no-plan",
        "--rules", "Use only the supplied prompt. Do not access host files, tools, MCP servers, hooks, plugins, or memory.",
    ]
    effort = _safe_text(opts.get("reasoning_effort") or (normalized.get("params") or {}).get("reasoning_effort"), "", 20).lower()
    if effort in {"none", "minimal", "low", "medium", "high", "xhigh", "max"}:
        command.extend(["--reasoning-effort", effort])
    if resume_id:
        command.extend(["--resume", resume_id])
    key = _credential_value(normalized, api_key)
    try:
        result = run_process(
            command,
            timeout=_safe_int(normalized.get("timeout_seconds"), 120, 5, 900),
            cancel=cancel_event,
            max_output_bytes=4 * 1024 * 1024,
            terminate_grace=0.75,
            owner="grok-build-call",
            cwd=GROK_TASK_DIR,
            env=_portable_env(normalized, api_key),
        )
        if result.canceled:
            raise InterruptedError("Grok Build call was cancelled and its process terminated")
        if result.timed_out:
            raise TimeoutError("Grok Build call timed out and its process terminated")
        try:
            payload = json.loads(result.stdout or "{}")
        except ValueError as exc:
            raise GrokProviderError("Grok Build returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise GrokProviderError("Grok Build returned a non-object result")
        if result.returncode != 0 or payload.get("type") == "error":
            raise GrokProviderError(_safe_text(payload.get("message") or result.stderr, "Grok Build failed", 1500))
    except Exception as exc:
        safe_error = str(exc)
        if key:
            safe_error = safe_error.replace(key, "***")
        lowered = safe_error.lower()
        state = "auth_required" if "auth" in lowered or "login" in lowered or "credential" in lowered else "error"
        return {
            "ok": False, "status": 502, "provider": PROVIDER_ID, "model": model,
            "state": state, "error": safe_error[:1500], "dependency": dependency,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    text = _safe_text(payload.get("text"), "", 2 * 1024 * 1024)
    session_id = _safe_text(payload.get("sessionId"), "", 200)
    if thread_mode == "resume_project" and session_id:
        _remember_thread(thread_key, session_id)
    return {
        "ok": True,
        "provider": PROVIDER_ID,
        "model": model,
        "message": {"role": "assistant", "content": text},
        "text": text,
        "finish_reason": _safe_text(payload.get("stopReason"), "completed", 80),
        "usage": _usage(payload),
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "dependency": dependency,
        "warnings": ["Grok Build runs in a sterile E-local workspace with all host tools denied by VME."],
        "grok": {
            "session_id": session_id,
            "request_id": _safe_text(payload.get("requestId"), "", 200),
            "thread_resumed": bool(resume_id),
            "thread_scope": thread_key,
            "home": str(GROK_HOME),
            "sandbox": "prompt_only_no_tools",
            "auto_update": False,
        },
    }


def list_models(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    del api_key
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=PROVIDER_ID))
    dependency = dependency_status(normalized)
    selected = _safe_text(normalized.get("model"), DEFAULT_MODEL, 160)
    ids = []
    for model in (DEFAULT_MODEL, selected):
        if model and model not in ids:
            ids.append(model)
    return {
        "ok": bool(dependency.get("installed")),
        "provider": PROVIDER_ID,
        "models": [{"id": model, "name": model, "provider": PROVIDER_ID,
                    "supported_parameters": ["reasoning_effort"]} for model in ids],
        "total": len(ids),
        "state": dependency.get("state"),
        "error": dependency.get("error") or "",
        "dependency": dependency,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def runtime_status(profile: dict[str, Any], *, api_key: str | None = None,
                   previous_fingerprint: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=PROVIDER_ID))
    dependency = dependency_status(normalized)
    key = _credential_value(normalized, api_key)
    authenticated = bool(key or dependency.get("cached_subscription_auth"))
    installed = bool(dependency.get("installed"))
    state = "ready" if installed and authenticated else ("auth_required" if installed else "missing_binary")
    selected = _safe_text(normalized.get("model"), DEFAULT_MODEL, 160)
    fingerprint = _fingerprint({"binary": dependency.get("binary"), "auth": authenticated, "model": selected})
    return {
        "ok": installed and authenticated,
        "state": state,
        "provider": PROVIDER_ID,
        "endpoint": {"base_url": "grok-build://local", "models_path": "managed binary",
                     "chat_path": "grok --no-auto-update -p ... --output-format json"},
        "model": {"selected": selected, "selected_available": installed,
                  "live_alias": selected, "ids": [DEFAULT_MODEL], "count": 1},
        "models": list_models(normalized).get("models") or [],
        "capabilities": {
            "modalities": {"text": True, "vision": False, "audio": False},
            "structured_output": "prompt_validated_json",
            "model_supported_parameters": ["reasoning_effort", "max_turns"],
            "task_scope": ["planning", "structured_json", "orchestrator_roles"],
            "media_generation": False,
            "sandbox_modes": ["prompt_only_no_tools"],
            "thread_modes": list(bridge_llm_settings.CODEX_THREAD_MODES),
        },
        "dependency": dependency,
        "auth": {"cached_subscription_auth": bool(dependency.get("cached_subscription_auth")),
                 "api_key_supplied": bool(key), "home": str(GROK_HOME)},
        "errors": [] if installed and authenticated else [{"probe": "auth" if installed else "binary", "state": state,
                    "error": "Sign in to Grok Build" if installed else dependency.get("error")}],
        "warnings": ["Live authentication is verified only when you run a bounded call."],
        "cache": {"fingerprint": fingerprint, "previous_fingerprint": previous_fingerprint or "",
                  "changed_since_previous_fingerprint": bool(previous_fingerprint and previous_fingerprint != fingerprint)},
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def chat_completion(profile: dict[str, Any], messages: list[dict[str, Any]] | None = None, *,
                    prompt: str | None = None, options: dict[str, Any] | None = None,
                    api_key: str | None = None) -> dict[str, Any]:
    return _run_turn(profile, messages, prompt=prompt, options=options, api_key=api_key)


def structured_completion(profile: dict[str, Any], messages: list[dict[str, Any]] | None = None, *,
                          prompt: str | None = None, schema: dict[str, Any] | None = None,
                          options: dict[str, Any] | None = None,
                          api_key: str | None = None) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {"ok": False, "status": 400, "provider": PROVIDER_ID, "error": "schema must be a JSON object"}
    base = _messages_to_prompt(messages, prompt)
    if not base:
        return {"ok": False, "status": 400, "provider": PROVIDER_ID,
                "error": "at least one message or prompt is required"}
    last_error = ""
    attempts: list[dict[str, Any]] = []
    for _attempt in range(MAX_STRUCTURED_ATTEMPTS):
        repair = f"\nPrevious output error: {last_error}\n" if last_error else ""
        structured_prompt = (
            f"{base}\n\nReturn only JSON matching this JSON Schema exactly. No markdown fences.\n"
            f"{json.dumps(schema, ensure_ascii=False, separators=(',', ':'))}{repair}"
        )
        result = _run_turn(profile, prompt=structured_prompt, options=options, api_key=api_key)
        attempt = {"ok": bool(result.get("ok")), "error": result.get("error", "")}
        attempts.append(attempt)
        if not result.get("ok"):
            result["attempts"] = attempts
            return result
        parsed, parse_error = parse_json_from_text(str(result.get("text") or ""))
        if parse_error:
            attempt["parse_error"] = parse_error
            last_error = parse_error
            continue
        errors = validate_json_schema(parsed, schema)
        if errors:
            attempt["schema_errors"] = errors[:5]
            last_error = "; ".join(errors[:5])
            continue
        return {"ok": True, "provider": PROVIDER_ID, "model": result.get("model"),
                "json": parsed, "text": result.get("text", ""), "usage": result.get("usage") or {},
                "elapsed_ms": result.get("elapsed_ms", 0), "attempts": attempts,
                "grok": result.get("grok") or {}}
    return {"ok": False, "status": 422, "provider": PROVIDER_ID,
            "model": bridge_llm_settings.normalize_profile(profile).get("model") or DEFAULT_MODEL,
            "error": last_error or "Grok Build did not return valid structured JSON", "attempts": attempts}


def compatibility_probe(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    status = runtime_status(profile, api_key=api_key)
    if not status.get("ok"):
        return {"ok": False, "state": status.get("state"), "provider": PROVIDER_ID,
                "model": bridge_llm_settings.normalize_profile(profile).get("model") or DEFAULT_MODEL,
                "warnings": status.get("warnings") or [], "probes": {"runtime_status": status},
                "support": {"json_schema": False, "json_object": False, "prompt_json": False,
                            "tool_calls": False, "streaming": False, "usage": False},
                "elapsed_ms": int((time.perf_counter() - started) * 1000)}
    probe = structured_completion(
        profile,
        prompt="Return an object whose ok field is true.",
        schema={"type": "object", "additionalProperties": False,
                "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
        options={"max_turns": 2},
        api_key=api_key,
    )
    return {
        "ok": bool(probe.get("ok")), "state": "ready" if probe.get("ok") else "error",
        "provider": PROVIDER_ID, "model": probe.get("model") or DEFAULT_MODEL,
        "warnings": ["One bounded live structured call was used."],
        "support": {"json_schema": bool(probe.get("ok")), "json_object": bool(probe.get("ok")),
                    "prompt_json": bool(probe.get("ok")), "tool_calls": False,
                    "streaming": "cli_available", "usage": bool((probe.get("usage") or {}))},
        "probes": {"runtime_status": {"ok": True, "state": "ready"}, "structured": probe},
        "execution_policy": {"tools_executed": False, "mutations_allowed": False,
                             "sandbox": "prompt_only_no_tools"},
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def test_provider(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    result = list_models(profile, api_key=api_key)
    if result.get("ok"):
        result["message"] = "Found managed Grok Build binary and its routing model preset"
    return result
