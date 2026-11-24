"""Bounded sign-in lifecycle for the E-local Grok Build provider."""
from __future__ import annotations

import copy
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import bridge_grok_provider as grok
import bridge_llm_settings
from bridge_core import DATA_DIR
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    bounded_payload,
    run_process,
    standardize_job_snapshot,
)


_LOGIN_LOCK = threading.RLock()
_LOGIN_JOBS: dict[str, dict[str, Any]] = {}
_LOGIN_CANCEL: dict[str, threading.Event] = {}
_LOGIN_FUTURES: dict[str, Any] = {}
_LATEST_LOGIN_ID = ""
_LOGIN_HISTORY_LIMIT = 20
_LOGIN_EXECUTOR = BoundedExecutor(
    f"grok-login-{id(_LOGIN_JOBS):x}",
    max_workers=1,
    max_queue=1,
)


def _safe_login_output(value: Any, default: str = "", limit: int = 1500) -> str:
    text = grok._safe_text(value, default, limit)
    lowered = text.lower()
    if any(marker in lowered for marker in ("access_token", "refresh_token", "id_token", "authorization: bearer")):
        return "[credential output redacted]"
    text = re.sub(r"\bxai-[A-Za-z0-9_-]{8,}\b", "xai-[redacted]", text)
    text = re.sub(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
        "[JWT redacted]",
        text,
    )
    if len(text) >= 80 and re.fullmatch(r"[A-Za-z0-9_+/=-]+", text):
        return "[credential output redacted]"
    return text


def auth_status(profile: dict[str, Any] | None = None) -> dict[str, Any]:
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=grok.PROVIDER_ID))
    dep = grok.dependency_status(normalized)
    key = grok._credential_value(normalized, None)
    return {
        "ok": bool(dep.get("installed")),
        "provider": grok.PROVIDER_ID,
        "binary_installed": bool(dep.get("installed")),
        "cached_subscription_auth": bool(dep.get("cached_subscription_auth")),
        "api_key_available": bool(key),
        "authenticated": bool(key or dep.get("cached_subscription_auth")),
        "home": str(grok.GROK_HOME),
        "home_inside_data_dir": grok._inside(grok.GROK_HOME, Path(DATA_DIR)),
        "dependency": dep,
        "login_job": get_login_job(),
    }


def _public_login_job(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    public = {key: copy.deepcopy(value) for key, value in job.items() if not key.startswith("_")}
    public["lifecycle"] = standardize_job_snapshot(public)
    return bounded_payload(public, max_bytes=128 * 1024)


def get_login_job(job_id: str = "") -> dict[str, Any] | None:
    with _LOGIN_LOCK:
        _reap_login_locked()
        selected = job_id or _LATEST_LOGIN_ID
        return _public_login_job(_LOGIN_JOBS.get(selected))


def _reap_login_locked() -> None:
    terminal = [
        (job_id, job) for job_id, job in _LOGIN_JOBS.items()
        if job.get("state") in {"succeeded", "failed", "cancelled", "timed-out"}
    ]
    terminal.sort(key=lambda row: float(row[1].get("finished_at") or 0.0))
    for job_id, _job in terminal[:-_LOGIN_HISTORY_LIMIT]:
        _LOGIN_JOBS.pop(job_id, None)
        _LOGIN_CANCEL.pop(job_id, None)
        _LOGIN_FUTURES.pop(job_id, None)


def _set_login_job(job_id: str, **updates: Any) -> None:
    with _LOGIN_LOCK:
        job = _LOGIN_JOBS.get(job_id)
        if not job:
            return
        job.update(updates)
        job["updated_at"] = time.time()
        if job.get("state") in {"succeeded", "failed", "cancelled", "timed-out"}:
            job["terminal"] = True
            job["finished_at"] = time.time()
        _reap_login_locked()


def _forget_login_future(job_id: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_FUTURES.pop(job_id, None)


def _run_login(job_id: str, profile: dict[str, Any], method: str, timeout_seconds: int) -> None:
    dep = grok.dependency_status(profile)
    cancel_event = _LOGIN_CANCEL[job_id]
    lines: list[str] = []

    def on_line(stream: str, line: str) -> None:
        safe = _safe_login_output(line, "", 1000)
        if safe:
            lines.append(f"{stream}: {safe}")
            del lines[:-80]
            _set_login_job(job_id, log_tail="\n".join(lines)[-16_000:])

    _set_login_job(job_id, state="running")
    command = [str(dep["binary"]), "--no-auto-update", "login"]
    if method == "device":
        command.append("--device-auth")
    try:
        result = run_process(
            command,
            timeout=timeout_seconds,
            cancel=cancel_event,
            max_output_bytes=256 * 1024,
            terminate_grace=0.75,
            owner="grok-build-login",
            cwd=grok.GROK_TASK_DIR,
            env=grok._portable_env(profile, include_api_key=False),
            line_callback=on_line,
        )
        if result.canceled:
            _set_login_job(job_id, state="cancelled", error="Grok sign-in cancelled")
        elif result.timed_out:
            _set_login_job(job_id, state="timed-out", error="Grok sign-in timed out")
        elif result.returncode != 0:
            _set_login_job(
                job_id,
                state="failed",
                returncode=result.returncode,
                error=_safe_login_output(result.stderr or result.stdout, "Grok sign-in failed", 1500),
            )
        elif (grok.GROK_HOME / "auth.json").is_file():
            _set_login_job(job_id, state="succeeded", returncode=0, cached_subscription_auth=True)
        else:
            _set_login_job(
                job_id,
                state="failed",
                returncode=0,
                error="Grok exited without publishing E-local cached authentication",
            )
    except Exception as exc:
        _set_login_job(job_id, state="failed", error=_safe_login_output(exc, "Grok sign-in failed", 1500))


def start_login(
    profile: dict[str, Any],
    *,
    confirm: bool = False,
    method: str = "device",
    timeout_seconds: int = 300,
) -> dict[str, Any]:
    global _LATEST_LOGIN_ID
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=grok.PROVIDER_ID))
    if confirm is not True:
        return {"ok": False, "status": 400, "error": "confirm=true is required before opening Grok sign-in"}
    selected_method = grok._safe_text(method, "device", 20).lower()
    if selected_method not in {"browser", "device"}:
        return {"ok": False, "status": 400, "error": "login method must be browser or device"}
    dep = grok.dependency_status(normalized)
    if not dep.get("installed"):
        return {"ok": False, "status": 503, "error": dep.get("error"), "dependency": dep}
    with _LOGIN_LOCK:
        _reap_login_locked()
        for existing in _LOGIN_JOBS.values():
            if existing.get("state") not in {"succeeded", "failed", "cancelled", "timed-out"}:
                return {"ok": True, "deduplicated": True, "job": _public_login_job(existing)}
        job_id = "grok_login_" + uuid.uuid4().hex[:16]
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
            "home": str(grok.GROK_HOME),
            "opens_browser": selected_method == "browser",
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
            grok._safe_int(timeout_seconds, 300, 30, 900),
            owner=f"grok-login:{job_id}",
        )
    except AdmissionRejected as exc:
        _set_login_job(job_id, state="failed", error=str(exc))
        return {"ok": False, "status": exc.status, "error": str(exc), "job": get_login_job(job_id)}
    with _LOGIN_LOCK:
        _LOGIN_FUTURES[job_id] = future
    future.add_done_callback(lambda _f: _forget_login_future(job_id))
    return {"ok": True, "job": _public_login_job(job)}


def cancel_login(job_id: str) -> dict[str, Any] | None:
    with _LOGIN_LOCK:
        job = _LOGIN_JOBS.get(job_id)
        event = _LOGIN_CANCEL.get(job_id)
        if not job:
            return None
        if job.get("state") in {"succeeded", "failed", "cancelled", "timed-out"}:
            return _public_login_job(job)
        if event:
            event.set()
        job["cancel_requested"] = True
        job["updated_at"] = time.time()
        return _public_login_job(job)


def shutdown_login_jobs(timeout: float = 3.0) -> dict[str, Any]:
    del timeout
    with _LOGIN_LOCK:
        for event in _LOGIN_CANCEL.values():
            event.set()
    _LOGIN_EXECUTOR.shutdown(wait=True, cancel_futures=True)
    active = sum(
        1
        for job in _LOGIN_JOBS.values()
        if job.get("state") not in {"succeeded", "failed", "cancelled", "timed-out"}
    )
    return {"ok": True, "active": active}
