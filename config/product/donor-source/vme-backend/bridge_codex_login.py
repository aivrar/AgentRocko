"""Bounded ChatGPT subscription login for the E-local Codex SDK runtime."""
from __future__ import annotations

import copy
import json
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import bridge_codex_provider as codex
import bridge_llm_settings
from bridge_core import DATA_DIR
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    bounded_payload,
    redact_text,
    run_process,
    standardize_job_snapshot,
)


_LOGIN_LOCK = threading.RLock()
_LOGIN_JOBS: dict[str, dict[str, Any]] = {}
_LOGIN_CANCEL: dict[str, threading.Event] = {}
_LOGIN_FUTURES: dict[str, Any] = {}
_LATEST_LOGIN_ID = ""
_LOGIN_HISTORY_LIMIT = 20
_TERMINAL = {"succeeded", "failed", "cancelled", "timed-out"}
_LOGIN_EXECUTOR = BoundedExecutor(
    f"codex-login-{id(_LOGIN_JOBS):x}",
    max_workers=1,
    max_queue=1,
)


def _safe_output(value: Any, default: str = "", limit: int = 1500) -> str:
    text = codex._safe_text(value, default, limit)
    lowered = text.lower()
    if any(marker in lowered for marker in (
        "access_token", "refresh_token", "id_token", "authorization: bearer", "openai_api_key",
    )):
        return "[credential output redacted]"
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}\b", "sk-[redacted]", text)
    text = re.sub(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
        "[JWT redacted]",
        text,
    )
    return redact_text(text, max_chars=limit)


def _safe_login_url(value: Any) -> str:
    text = codex._safe_text(value, "", 4000)
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    hostname = str(parsed.hostname or "").rstrip(".").lower()
    official = (
        hostname in {"openai.com", "chatgpt.com"}
        or hostname.endswith(".openai.com")
        or hostname.endswith(".chatgpt.com")
    )
    if parsed.scheme != "https" or not official or parsed.username or parsed.password:
        return ""
    return text


def _auth_file() -> Path:
    path = (codex.CODEX_HOME / "auth.json").resolve()
    if not codex._inside(path, Path(DATA_DIR)):
        raise RuntimeError("Codex auth path escaped the portable data directory")
    return path


def auth_status(profile: dict[str, Any] | None = None) -> dict[str, Any]:
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=codex.PROVIDER_ID))
    dep = codex.dependency_status()
    auth_file = _auth_file()
    cached = auth_file.is_file() and not auth_file.is_symlink()
    if cached:
        try:
            cached = 0 < auth_file.stat().st_size <= 8 * 1024 * 1024
        except OSError:
            cached = False
    return {
        "ok": bool(dep.get("installed")),
        "provider": codex.PROVIDER_ID,
        "binary_installed": bool(dep.get("installed")),
        "cached_subscription_auth": cached,
        "authenticated": cached,
        "api_key_available": bool(codex._credential_value(normalized, None)),
        "home": str(codex.CODEX_HOME),
        "home_inside_data_dir": codex._inside(codex.CODEX_HOME, Path(DATA_DIR)),
        "credentials_store": "file",
        "dependency": dep,
        "login_job": get_login_job(),
    }


def _public_job(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    public = {key: copy.deepcopy(value) for key, value in job.items() if not key.startswith("_")}
    public["lifecycle"] = standardize_job_snapshot(public)
    return bounded_payload(public, max_bytes=128 * 1024)


def _reap_locked() -> None:
    terminal = [
        (job_id, job) for job_id, job in _LOGIN_JOBS.items() if job.get("state") in _TERMINAL
    ]
    terminal.sort(key=lambda row: float(row[1].get("finished_at") or 0.0))
    for job_id, _job in terminal[:-_LOGIN_HISTORY_LIMIT]:
        _LOGIN_JOBS.pop(job_id, None)
        _LOGIN_CANCEL.pop(job_id, None)
        _LOGIN_FUTURES.pop(job_id, None)


def get_login_job(job_id: str = "") -> dict[str, Any] | None:
    with _LOGIN_LOCK:
        _reap_locked()
        return _public_job(_LOGIN_JOBS.get(job_id or _LATEST_LOGIN_ID))


def _set_job(job_id: str, **updates: Any) -> None:
    with _LOGIN_LOCK:
        job = _LOGIN_JOBS.get(job_id)
        if not job:
            return
        for key, value in updates.items():
            job[key] = bounded_payload(value, max_bytes=32 * 1024)
        job["updated_at"] = time.time()
        if job.get("state") in _TERMINAL:
            job["terminal"] = True
            job["finished_at"] = time.time()
        _reap_locked()


def _run_login(job_id: str, profile: dict[str, Any], method: str, timeout_seconds: int) -> None:
    cancel_event = _LOGIN_CANCEL[job_id]
    worker = Path(__file__).with_name("bridge_codex_login_worker.py")
    lines: list[str] = []
    worker_error = ""
    security_error = ""

    def on_line(stream: str, line: str) -> None:
        nonlocal worker_error, security_error
        if stream == "stdout":
            try:
                event = json.loads(line)
            except (TypeError, ValueError):
                event = None
            if isinstance(event, dict):
                kind = str(event.get("event") or "")
                if kind == "authorization":
                    auth_url = _safe_login_url(event.get("auth_url"))
                    verification_url = _safe_login_url(event.get("verification_url"))
                    if not auth_url and not verification_url:
                        security_error = "Codex login worker returned a non-OpenAI authorization URL"
                        cancel_event.set()
                        return
                    _set_job(
                        job_id,
                        state="awaiting-user",
                        auth_url=auth_url,
                        verification_url=verification_url,
                        user_code=codex._safe_text(event.get("user_code"), "", 200),
                    )
                    return
                if kind == "completed":
                    _set_job(job_id, state="finalizing")
                    return
                if kind == "error":
                    worker_error = _safe_output(event.get("error"), "Codex sign-in failed", 1500)
                    return
        safe = _safe_output(line, "", 1000)
        if safe:
            lines.append(f"{stream}: {safe}")
            del lines[:-80]
            _set_job(job_id, log_tail="\n".join(lines)[-16_000:])

    _set_job(job_id, state="running")
    payload = json.dumps({"method": method, "profile": profile}, ensure_ascii=False).encode("utf-8")
    try:
        result = run_process(
            [str(Path(sys.executable).resolve()), "-B", str(worker)],
            timeout=timeout_seconds,
            cancel=cancel_event,
            input_bytes=payload,
            max_input_bytes=256 * 1024,
            max_output_bytes=256 * 1024,
            terminate_grace=0.75,
            owner="codex-chatgpt-login",
            cwd=Path(__file__).resolve().parent,
            env=codex._portable_codex_env(),
            line_callback=on_line,
        )
        if security_error:
            _set_job(job_id, state="failed", error=security_error)
        elif result.canceled:
            _set_job(job_id, state="cancelled", error="Codex sign-in cancelled")
        elif result.timed_out:
            _set_job(job_id, state="timed-out", error="Codex sign-in timed out")
        elif result.returncode != 0:
            _set_job(
                job_id,
                state="failed",
                returncode=result.returncode,
                error=worker_error or _safe_output(result.stderr, "Codex sign-in failed", 1500),
            )
        elif _auth_file().is_file():
            _set_job(job_id, state="succeeded", returncode=0, cached_subscription_auth=True)
        else:
            _set_job(
                job_id,
                state="failed",
                returncode=0,
                error="Codex completed login without publishing E-local authentication",
            )
    except Exception as exc:
        _set_job(job_id, state="failed", error=_safe_output(exc, "Codex sign-in failed", 1500))


def start_login(
    profile: dict[str, Any],
    *,
    confirm: bool = False,
    method: str = "device",
    timeout_seconds: int = 600,
) -> dict[str, Any]:
    global _LATEST_LOGIN_ID
    if confirm is not True:
        return {"ok": False, "status": 400, "error": "confirm=true is required before opening Codex sign-in"}
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=codex.PROVIDER_ID))
    selected_method = codex._safe_text(method, "device", 20).lower()
    if selected_method not in {"browser", "device"}:
        return {"ok": False, "status": 400, "error": "login method must be browser or device"}
    dep = codex.dependency_status()
    if not dep.get("installed"):
        return {"ok": False, "status": 503, "error": dep.get("error"), "dependency": dep}
    with _LOGIN_LOCK:
        _reap_locked()
        for existing in _LOGIN_JOBS.values():
            if existing.get("state") not in _TERMINAL:
                return {"ok": True, "deduplicated": True, "job": _public_job(existing)}
        job_id = "codex_login_" + uuid.uuid4().hex[:16]
        now = time.time()
        job = {
            "id": job_id,
            "state": "queued",
            "method": selected_method,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
            "terminal": False,
            "error": "",
            "log_tail": "",
            "home": str(codex.CODEX_HOME),
            "opens_browser": selected_method == "browser",
            "auth_url": "",
            "verification_url": "",
            "user_code": "",
        }
        _LOGIN_JOBS[job_id] = job
        _LOGIN_CANCEL[job_id] = threading.Event()
        _LATEST_LOGIN_ID = job_id
    try:
        future = _LOGIN_EXECUTOR.submit(
            _run_login,
            job_id,
            normalized,
            selected_method,
            codex._safe_int(timeout_seconds, 600, 60, 1800),
            owner=f"codex-login:{job_id}",
        )
    except AdmissionRejected as exc:
        _set_job(job_id, state="failed", error=str(exc))
        return {"ok": False, "status": exc.status, "error": str(exc), "job": get_login_job(job_id)}
    with _LOGIN_LOCK:
        _LOGIN_FUTURES[job_id] = future
    future.add_done_callback(lambda _f: _forget_future(job_id))
    return {"ok": True, "job": _public_job(job)}


def _forget_future(job_id: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_FUTURES.pop(job_id, None)


def cancel_login(job_id: str) -> dict[str, Any] | None:
    with _LOGIN_LOCK:
        job = _LOGIN_JOBS.get(job_id)
        event = _LOGIN_CANCEL.get(job_id)
        if not job:
            return None
        if job.get("state") in _TERMINAL:
            return _public_job(job)
        if event:
            event.set()
        job["cancel_requested"] = True
        job["updated_at"] = time.time()
        return _public_job(job)


def logout(profile: dict[str, Any] | None = None, *, confirm: bool = False) -> dict[str, Any]:
    if confirm is not True:
        return {"ok": False, "status": 400, "error": "confirm=true is required before clearing Codex authentication"}
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=codex.PROVIDER_ID))
    dep = codex.dependency_status()
    warnings: list[str] = []
    if dep.get("installed"):
        try:
            codex._isolated_sdk_call(
                {"kind": "logout", "profile": normalized, "api_key": ""},
                60,
            )
        except Exception as exc:
            warnings.append(_safe_output(exc, "Codex logout RPC failed", 1000))
    auth_file = _auth_file()
    auth_file.unlink(missing_ok=True)
    auth_file.with_suffix(".json.tmp").unlink(missing_ok=True)
    return {
        "ok": not auth_file.exists(),
        "provider": codex.PROVIDER_ID,
        "authenticated": auth_file.exists(),
        "warnings": warnings,
        "home": str(codex.CODEX_HOME),
    }


def shutdown_login_jobs(timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.0, float(timeout))
    with _LOGIN_LOCK:
        for event in _LOGIN_CANCEL.values():
            event.set()
        futures = list(_LOGIN_FUTURES.values())
    for future in futures:
        future.cancel()
    while any(not future.done() for future in futures) and time.monotonic() < deadline:
        time.sleep(0.025)
    _LOGIN_EXECUTOR.shutdown(wait=False, cancel_futures=True)
    active = sum(1 for job in _LOGIN_JOBS.values() if job.get("state") not in _TERMINAL)
    pending = sum(1 for future in futures if not future.done())
    return {"ok": pending == 0, "active": active, "pending": pending}
