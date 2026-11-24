"""Process-lifetime AI credentials for the trusted local VME bridge.

Secrets in this module are intentionally never serialized. The public helpers
return presence/source metadata only; provider code uses ``get_session_secret``
to retrieve a value immediately before a request.
"""
from __future__ import annotations

import os
import re
import threading
from typing import Any

from bridge_reliability import register_personal_value


MAX_SESSION_CREDENTIALS = 64
MAX_CREDENTIAL_CHARS = 16_384
_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_lock = threading.RLock()
_session_credentials: dict[str, str] = {}


def normalize_profile_id(value: Any) -> str:
    profile_id = str(value or "").strip()
    return profile_id if _PROFILE_ID_RE.fullmatch(profile_id) else ""


def set_session_secret(profile_id: Any, credential: Any) -> dict[str, Any]:
    normalized_id = normalize_profile_id(profile_id)
    if not normalized_id:
        raise ValueError("valid profile_id is required")
    secret = str(credential or "").strip()
    if not secret:
        raise ValueError("credential is required")
    if len(secret) > MAX_CREDENTIAL_CHARS:
        raise ValueError(f"credential exceeds {MAX_CREDENTIAL_CHARS} characters")
    with _lock:
        if normalized_id not in _session_credentials and len(_session_credentials) >= MAX_SESSION_CREDENTIALS:
            raise ValueError(f"session credential limit reached ({MAX_SESSION_CREDENTIALS})")
        _session_credentials[normalized_id] = secret
    register_personal_value(secret)
    return {"profile_id": normalized_id, "present": True, "source": "session"}


def get_session_secret(profile_id: Any) -> str:
    normalized_id = normalize_profile_id(profile_id)
    if not normalized_id:
        return ""
    with _lock:
        return _session_credentials.get(normalized_id, "")


def clear_session_secret(profile_id: Any) -> dict[str, Any]:
    normalized_id = normalize_profile_id(profile_id)
    if not normalized_id:
        raise ValueError("valid profile_id is required")
    with _lock:
        removed = _session_credentials.pop(normalized_id, None) is not None
    return {"profile_id": normalized_id, "present": False, "source": "none", "cleared": removed}


def clear_all_session_secrets() -> int:
    with _lock:
        count = len(_session_credentials)
        _session_credentials.clear()
    return count


def session_profile_ids() -> list[str]:
    with _lock:
        return sorted(_session_credentials)


def credential_status(profile: Any) -> dict[str, Any]:
    source = profile if isinstance(profile, dict) else {}
    profile_id = normalize_profile_id(source.get("id"))
    credential_ref = str(source.get("credential_ref") or "").strip()
    session_present = bool(get_session_secret(profile_id))
    environment_configured = credential_ref.lower().startswith("env:")
    environment_present = False
    if environment_configured:
        name = credential_ref[4:].strip()
        if name and len(name) <= 80 and all(ch.isalnum() or ch == "_" for ch in name):
            environment_present = bool(os.environ.get(name))
    if session_present:
        selected_source = "session"
    elif environment_present:
        selected_source = "environment"
    elif environment_configured:
        selected_source = "environment_missing"
    else:
        selected_source = "none"
    return {
        "profile_id": profile_id,
        "present": session_present or environment_present,
        "source": selected_source,
        "session_present": session_present,
        "environment_configured": environment_configured,
        "environment_present": environment_present,
    }
