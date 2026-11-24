"""TTS server bridge â€” orchestrates the local tts_server FastAPI app.

The TTS server (E:/tts_server) is a separate linbox app that exposes a rich
FastAPI surface for text-to-speech generation across several models (XTTS,
Fish, Higgs, Parler, Dia, VibeVoice, etc.). This module is the bridge-side
glue that lets the video-maker-editor frontend:

  - probe install state, models, voices, schemas
  - upload reference voices, install models
  - submit a TTS job, watch it, and pull the result back as a media-item
    that drops straight onto the timeline (same shape as bridge_audiogen)
  - optionally generate an SRT + word-level timing JSON alongside the audio

Design notes:

  * Authentication: the TTS server requires an ``X-TTS-API-Token`` header.
    The video editor is local-only, so we just lift the token off disk
    (``RUN_DIR/api_token``) and forward it. Users never see it. Env vars
    ``VME_TTS_URL`` / ``VME_TTS_TOKEN_FILE`` / ``VME_TTS_TOKEN`` let power
    users override.
  * Job model: TTS jobs can take minutes, so we use the standard async
    pattern â€” ``generate_async`` returns a local job id immediately, a
    background thread polls the server, and the frontend polls us.
  * Delivery: we pass ``deliver_to`` so the server drops audio + SRT +
    timing JSON straight into ``cache/generated/tts/<jobid>/`` and purges
    its scratch dir. No double-buffering, no extra HTTP downloads.
  * register_ref: on success we wrap the final audio in the standard
    media-item shape (same as bridge_audiogen.generate) and the frontend
    feeds it to ``MediaLibrary.absorbItem`` + ``Timeline.addClip``.
"""
from __future__ import annotations

import contextlib
import copy
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import Any

import bridge_storage
from bridge_core import CACHE_DIR, is_wsl, log, register_ref, to_wsl_path
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    bounded_payload,
    redact_text,
    env_bool,
    env_float,
    env_int,
    env_string,
    standardize_job_snapshot,
)


# â”€â”€ Config â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# All three of these are env-overridable so a power user can point the
# editor at a remote TTS server or a token in a custom location. The
# defaults are tuned for the typical local-only setup where both apps
# live on the same Windows host.
# WSL detection + Windowsâ†’WSL path translation come from bridge_core â€” one
# source of truth instead of a third divergent copy. (Audit L34)
_is_wsl = is_wsl
_TTS_REGISTRY_USER_SCAN_MAX_ENTRIES = env_int(
    "VME_TTS_REGISTRY_USER_SCAN_MAX_ENTRIES", 256, 16, 4_096
)


def _win_path_to_here(raw: str) -> Path:
    return Path(to_wsl_path(raw or ""))


def _env_flag(name: str) -> bool:
    return env_bool(name, False)


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    out: list[Path] = []
    for path in paths:
        key = str(path).lower() if os.name == "nt" else str(path)
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


def _registry_candidates() -> list[Path]:
    if _env_flag("VME_TTS_DISABLE_REGISTRY"):
        return []
    out: list[Path] = []
    local = env_string("LOCALAPPDATA", "", max_length=32_000, sensitive=True)
    if local:
        out.append(_win_path_to_here(local) / "AppHub" / "registry" / "tts_server.json")
    profile = env_string("USERPROFILE", "", max_length=32_000, sensitive=True)
    if profile:
        out.append(_win_path_to_here(profile) / "AppData" / "Local" / "AppHub" / "registry" / "tts_server.json")
    if _is_wsl():
        for user in (
            env_string("USERNAME", "", max_length=256, sensitive=True),
            env_string("USER", "", max_length=256, sensitive=True),
        ):
            if user:
                out.append(Path("/mnt/c/Users") / user / "AppData" / "Local" / "AppHub" / "registry" / "tts_server.json")
        users = Path("/mnt/c/Users")
        walk = bridge_storage.WalkState()
        for user_dir, is_dir in bridge_storage.bounded_walk(
            users,
            walk,
            max_entries=_TTS_REGISTRY_USER_SCAN_MAX_ENTRIES,
            recursive=False,
        ):
            if is_dir:
                candidate = (
                    user_dir / "AppData" / "Local" / "AppHub" / "registry"
                    / "tts_server.json"
                )
                try:
                    if candidate.is_file():
                        out.append(candidate)
                except OSError as exc:
                    # A Windows profile can be visible under /mnt/c/Users but
                    # still be unreadable to the WSL user.  Optional companion
                    # discovery must never make the editor itself unimportable.
                    walk.errors.append(f"{candidate}: {exc}")
        if walk.truncated or walk.errors:
            log.warning("tts: Windows-user registry discovery scan was incomplete")
    return _dedupe_paths(out)


def _load_registry_with_path() -> tuple[dict, Path | None]:
    for path in _registry_candidates():
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        if isinstance(data, dict):
            return data, path
    return {}, None


def _load_registry() -> dict:
    return _load_registry_with_path()[0]


def _registry_token(registry: dict) -> str:
    try:
        auth = registry.get("auth") if isinstance(registry, dict) else {}
        if isinstance(auth, dict):
            return str(auth.get("token") or "").strip()
    except Exception:
        pass
    return ""


def _configured_known_paths() -> list[str]:
    raw = env_string("VME_TTS_KNOWN_PATHS", "", max_length=32_000, sensitive=True)
    # An explicitly empty value means "do not probe legacy locations". This
    # is used by portable/isolated runs and is distinct from an unset value.
    if "VME_TTS_KNOWN_PATHS" in os.environ:
        return [item.strip() for item in re.split(r"[;\n]", raw) if item.strip()]
    return ["E:\\tts_server"]


def _configured_path_style() -> str:
    style = env_string("VME_TTS_PATH_STYLE", "", max_length=16).lower()
    if style in ("wsl", "linux"):
        return "wsl"
    if style in ("native", "windows", "win"):
        return "native"
    if style:
        log.warning("tts: ignoring unknown VME_TTS_PATH_STYLE=%r", style)
    return ""


def _app_dir_candidates(registry: dict) -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    env_dir = env_string("VME_TTS_APP_DIR", "", max_length=32_000, sensitive=True)
    if env_dir:
        out.append((_win_path_to_here(env_dir.strip('"').strip("'")), "env:VME_TTS_APP_DIR"))
    reg_dir = ""
    if isinstance(registry, dict):
        reg_dir = str(registry.get("app_dir") or "").strip()
    if reg_dir:
        out.append((_win_path_to_here(reg_dir), "apphub_registry"))
    for raw in _configured_known_paths():
        out.append((_win_path_to_here(raw), "known_paths"))

    deduped: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for path, source in out:
        key = str(path).lower() if os.name == "nt" else str(path)
        if key in seen:
            continue
        seen.add(key)
        deduped.append((path, source))
    return deduped


def _discover_app_dir(registry: dict) -> tuple[Path | None, str, list[str]]:
    candidates = _app_dir_candidates(registry)
    for path, source in candidates:
        if path.is_dir():
            return path.resolve(), source, [str(p) for p, _s in candidates]
    return None, "", [str(p) for p, _s in candidates]


_TTS_REGISTRY, _TTS_REGISTRY_PATH = _load_registry_with_path()
_TTS_APP_DIR, _TTS_APP_DIR_SOURCE, _TTS_APP_DIR_CANDIDATES = _discover_app_dir(_TTS_REGISTRY)


def _endpoint_alive(base_url: str, timeout: float | None = None) -> bool:
    if timeout is None:
        timeout = env_float("VME_TTS_DISCOVERY_TIMEOUT", 0.2, 0.05, 3.0)
    try:
        req = urllib.request.Request(
            base_url.rstrip("/") + "/health",
            method="GET",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= int(getattr(resp, "status", 0)) < 300
    except Exception:
        return False


def _host_is_local(hostname: str) -> bool:
    """True for loopback / private / link-local hosts â€” the only places the
    legitimate local TTS peer can live (127.x or the WSL2 NAT 172.x NIC).
    Public IPs and bare domain names are rejected so a hostile AppHub registry
    file can't redirect the editor (and its forwarded token) off-box."""
    hn = (hostname or "").strip().lower()
    if hn in ("localhost", "localhost.localdomain", "ip6-localhost"):
        return True
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def _endpoint_is_trusted(raw: str) -> bool:
    """A registry-advertised endpoint is trusted only if it is http(s) to a
    local host. The registry file is writable by any same-user process, so it
    is treated as untrusted input (audit H15/M35)."""
    try:
        parts = urllib.parse.urlsplit(raw)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and _host_is_local(parts.hostname or "")


def _discover_base_url() -> str:
    env_url = (
        env_string("VME_TTS_URL", "", max_length=4096, sensitive=True)
        or env_string("VME_TTS_SERVER_URL", "", max_length=4096, sensitive=True)
    )
    if env_url:
        # An explicit env override is a deliberate, trusted user config (it may
        # legitimately point at a remote server) â€” accept it verbatim.
        return env_url.rstrip("/")
    endpoints = _TTS_REGISTRY.get("endpoints") if isinstance(_TTS_REGISTRY, dict) else {}
    if not isinstance(endpoints, dict):
        endpoints = {}
    keys = ("wsl_api", "wsl_gateway", "api", "gateway") if _is_wsl() else (
        "api", "gateway", "wsl_api", "wsl_gateway")
    for key in keys:
        raw = str(endpoints.get(key) or "").strip()
        if not raw.startswith(("http://", "https://")):
            continue
        if not _endpoint_is_trusted(raw):
            log.warning("tts: rejecting non-local registry endpoint %s=%s "
                        "(untrusted; only local hosts are honored)", key, raw)
            continue
        base_url = raw.rstrip("/")
        if _endpoint_alive(base_url):
            return base_url
        log.warning("tts: skipping unreachable discovered endpoint %s=%s", key, base_url)
    return "http://127.0.0.1:8300"


def _discover_token_file(registry: dict) -> str:
    env_file = env_string("VME_TTS_TOKEN_FILE", "", max_length=32_000, sensitive=True)
    if env_file:
        return str(_win_path_to_here(env_file.strip('"').strip("'")))
    app_dir, _source, _candidates = _discover_app_dir(registry)
    if app_dir is not None:
        return str(app_dir / "output" / "run" / "api_token")
    return str(_win_path_to_here("E:\\tts_server\\output\\run\\api_token"))


def _refresh_discovery() -> None:
    """Refresh AppHub/known-path discovery for explicit reconnect attempts."""
    global _TTS_REGISTRY, _TTS_REGISTRY_PATH
    global _TTS_APP_DIR, _TTS_APP_DIR_SOURCE, _TTS_APP_DIR_CANDIDATES
    global _REGISTRY_TOKEN, DEFAULT_BASE_URL, _BASE_URL_IS_LOCAL, DEFAULT_TOKEN_FILE

    _TTS_REGISTRY, _TTS_REGISTRY_PATH = _load_registry_with_path()
    _TTS_APP_DIR, _TTS_APP_DIR_SOURCE, _TTS_APP_DIR_CANDIDATES = _discover_app_dir(_TTS_REGISTRY)
    _REGISTRY_TOKEN = _registry_token(_TTS_REGISTRY)
    DEFAULT_BASE_URL = _discover_base_url()
    try:
        _BASE_URL_IS_LOCAL = _host_is_local(urllib.parse.urlsplit(DEFAULT_BASE_URL).hostname or "")
    except ValueError:
        _BASE_URL_IS_LOCAL = False
    DEFAULT_TOKEN_FILE = _discover_token_file(_TTS_REGISTRY)
    _invalidate_token_cache()


DEFAULT_BASE_URL = _discover_base_url()
try:
    _BASE_URL_IS_LOCAL = _host_is_local(urllib.parse.urlsplit(DEFAULT_BASE_URL).hostname or "")
except ValueError:
    _BASE_URL_IS_LOCAL = False

DEFAULT_TOKEN_FILE = _discover_token_file(_TTS_REGISTRY)
_REGISTRY_TOKEN = _registry_token(_TTS_REGISTRY)
DEFAULT_TOKEN = env_string("VME_TTS_TOKEN", "", max_length=16_384, sensitive=True)

# Where the TTS server drops its deliveries. One subdir per job so a
# cancelled / partial job doesn't pollute the next one.
OUT_DIR = CACHE_DIR / "generated" / "tts"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Job lifecycle constants.
POLL_INTERVAL_SECS = 1.5
JOB_TTL_SECONDS = 1800            # finished jobs reaped after 30 min
# Cap on concurrently-active (non-terminal) TTS jobs. Without it, a buggy or
# automated submission loop accumulates live daemon watcher threads (each up to
# ~1 h) and unbounded _jobs entries. (Audit L10)
MAX_ACTIVE_TTS_JOBS = env_int("VME_TTS_ACTIVE_CAP", 3, 1, 64)
MAX_RETAINED_TTS_JOBS = env_int("VME_TTS_JOB_HISTORY", 100, 10, 1000)
HTTP_TIMEOUT_SECS = 60            # control/RPC calls
DOWNLOAD_TIMEOUT_SECS = 300       # streaming output download fallback
MAX_GENERATE_WAIT_SECS = 60 * 60  # absolute ceiling on a single job
SRT_SIDECAR_WAIT_SECS = 90        # Whisper sidecars can lag behind audio
SRT_SIDECAR_POLL_SECS = 2.0

# Shared Phase-06 resource contract.  The companion and every local fallback
# use these same ceilings so changing provider cannot silently remove a bound.
TTS_MAX_TEXT_CHARS = env_int("VME_TTS_ITEM_TEXT_CHARS", 8_000, 64, 100_000)
TTS_MAX_CONTROL_REQUEST_BYTES = env_int(
    "VME_TTS_CONTROL_REQUEST_MB", 2, 1, 16) * 1024 * 1024
TTS_MAX_CONTROL_RESPONSE_BYTES = env_int(
    "VME_TTS_CONTROL_RESPONSE_MB", 4, 1, 32) * 1024 * 1024
TTS_MAX_AUDIO_BYTES = env_int("VME_TTS_ITEM_OUTPUT_MB", 64, 1, 1024) * 1024 * 1024
TTS_MIN_FREE_BYTES = env_int("VME_TTS_MIN_FREE_MB", 256, 0, 16_384) * 1024 * 1024
TTS_DELIVERY_SCAN_MAX_ENTRIES = env_int(
    "VME_TTS_DELIVERY_SCAN_MAX_ENTRIES", 4_096, 64, 100_000
)
# One direct job may produce audio plus both bounded sidecars.  The extra MiB
# covers manifests and container headers without turning every provider into a
# separate storage-policy implementation.
TTS_JOB_STORAGE_BUDGET_BYTES = (
    TTS_MAX_AUDIO_BYTES + (2 * TTS_MAX_CONTROL_RESPONSE_BYTES) + 1024 * 1024
)
TTS_SETUP_STATUS_TIMEOUT_SECS = env_float(
    "VME_TTS_SETUP_STATUS_SECONDS", 10.0, 2.0, 30.0)

# Audio formats the server can emit; used to find the audio file in the
# deliver_to dir when the server doesn't echo the exact filename.
KNOWN_AUDIO_EXTS = (".wav", ".mp3", ".ogg", ".flac", ".m4a")
_WIN_ABS_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")


def _cancel_is_set(cancel: Any = None) -> bool:
    try:
        return bool(cancel is not None and cancel.is_set())
    except Exception:
        return False


def _response_content_length(headers: Any) -> int | None:
    try:
        raw = headers.get("Content-Length")
        if raw in (None, ""):
            return None
        value = int(str(raw), 10)
        return value if value >= 0 else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def _read_response_bounded(
    response: Any,
    *,
    max_bytes: int,
    deadline: float | None = None,
    cancel: Any = None,
) -> bytes:
    """Read an HTTP response with a hard byte ceiling and cooperative deadline.

    ``urlopen`` still supplies the per-socket timeout; the explicit deadline
    prevents a peer that sends tiny chunks forever from extending the request
    indefinitely.  The surrounding context manager closes the response on all
    exits.
    """
    limit = max(1, int(max_bytes))
    declared = _response_content_length(getattr(response, "headers", None))
    if declared is not None and declared > limit:
        raise TtsServerError(
            f"TTS response declares {declared} bytes; limit is {limit}", 413)
    chunks: list[bytes] = []
    total = 0
    while True:
        if _cancel_is_set(cancel):
            raise TtsServerError("TTS response read cancelled", 409)
        if deadline is not None and time.monotonic() >= deadline:
            raise TtsServerError("TTS response read exceeded its deadline", 504)
        reader = getattr(response, "read1", None)
        if not callable(reader):
            reader = response.read
        chunk = reader(min(64 * 1024, limit + 1 - total))
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise TtsServerError(
                f"TTS response exceeded {limit} bytes", 413)
        chunks.append(bytes(chunk))
    if declared is not None and total != declared:
        raise TtsServerError(
            f"TTS response was truncated ({total}/{declared} bytes)", 502)
    return b"".join(chunks)


def validate_audio_file(path: Path | str, *, max_bytes: int = TTS_MAX_AUDIO_BYTES) -> dict[str, Any]:
    """Validate the generated artifact before registration or timeline use."""
    audio = Path(path).resolve()
    if not audio.is_file():
        raise TtsServerError("TTS output file is missing", 502)
    size = audio.stat().st_size
    limit = max(1, int(max_bytes))
    if size <= 0 or size > limit:
        raise TtsServerError(
            f"TTS output size {size} is outside the allowed 1..{limit} bytes", 413)
    ext = audio.suffix.lower()
    if ext not in KNOWN_AUDIO_EXTS:
        raise TtsServerError(f"unsupported TTS audio format: {ext or '<none>'}", 422)
    with audio.open("rb") as handle:
        head = handle.read(16)
    if ext == ".wav":
        if len(head) < 12 or head[:4] not in (b"RIFF", b"RF64") or head[8:12] != b"WAVE":
            raise TtsServerError("TTS WAV output has an invalid header", 422)
        try:
            with wave.open(str(audio), "rb") as handle:
                frames = int(handle.getnframes())
                rate = int(handle.getframerate())
                channels = int(handle.getnchannels())
            if frames <= 0 or rate <= 0 or channels <= 0:
                raise ValueError("empty WAV stream")
        except (EOFError, OSError, ValueError, wave.Error) as exc:
            raise TtsServerError(f"TTS WAV output is malformed: {exc}", 422) from exc
    elif ext == ".mp3" and not (
        head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    ):
        raise TtsServerError("TTS MP3 output has an invalid header", 422)
    elif ext == ".ogg" and not head.startswith(b"OggS"):
        raise TtsServerError("TTS OGG output has an invalid header", 422)
    elif ext == ".flac" and not head.startswith(b"fLaC"):
        raise TtsServerError("TTS FLAC output has an invalid header", 422)
    elif ext == ".m4a" and (len(head) < 8 or head[4:8] != b"ftyp"):
        raise TtsServerError("TTS M4A output has an invalid header", 422)
    return {"path": str(audio), "size": size, "format": ext[1:]}


# â”€â”€ Errors â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
class TtsServerError(RuntimeError):
    """Raised on any non-2xx response from the TTS server.

    Carries the HTTP status code so the bridge route layer can map it to
    the right outbound status (412 for not-ready, 409 for busy, 502 for
    upstream errors, etc.).
    """
    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = int(status)
        self.body = body or ""


class TtsUnreachable(TtsServerError):
    """Raised when the TTS server isn't running / isn't bound."""


class TtsAuthError(TtsServerError):
    """Raised on 401 â€” token missing or wrong."""


# â”€â”€ Token handling â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
_token_lock = threading.Lock()
_token_cache: dict[str, Any] = {"value": "", "mtime": 0.0, "source": ""}


def _read_token_file(path: str) -> str:
    """Read the api_token file. Returns '' if missing â€” caller decides
    whether that's fatal. We don't crash here so the frontend can show a
    friendly 'TTS server not configured' state instead of stack-tracing
    on boot."""
    try:
        p = Path(path)
        if not p.is_file():
            return ""
        size = int(p.stat().st_size)
        if size <= 0 or size > 64 * 1024:
            log.warning("tts: token file size is outside its 64 KiB contract: %s", path)
            return ""
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except Exception as e:
        log.warning("tts: token file read failed (%s): %s", path, e)
        return ""


def _read_registry_token() -> str:
    try:
        data = _load_registry()
        auth = data.get("auth") if isinstance(data, dict) else {}
        if isinstance(auth, dict):
            return str(auth.get("token") or "").strip()
    except Exception:
        pass
    return ""


def _current_token() -> str:
    """Return the active API token, with on-disk-mtime invalidation.

    Cached so we don't hit the filesystem on every HTTP call, but a token
    rotation on the TTS server side picks up automatically once the file's
    mtime changes.
    """
    if DEFAULT_TOKEN:
        return DEFAULT_TOKEN
    with _token_lock:
        try:
            p = Path(DEFAULT_TOKEN_FILE)
            mt = p.stat().st_mtime if p.is_file() else 0.0
        except Exception:
            mt = 0.0
        if mt and mt == _token_cache["mtime"] and _token_cache["value"]:
            return _token_cache["value"]
        tok = _read_token_file(DEFAULT_TOKEN_FILE)
        source = DEFAULT_TOKEN_FILE if tok else ""
        if not tok:
            tok = _read_registry_token() or _REGISTRY_TOKEN
            source = "registry" if tok else ""
        _token_cache["value"] = tok
        _token_cache["mtime"] = mt
        _token_cache["source"] = source
        return tok


def _invalidate_token_cache() -> None:
    if DEFAULT_TOKEN:
        return
    with _token_lock:
        _token_cache.update({"value": "", "mtime": 0.0, "source": ""})


def discovery_info() -> dict:
    path_style = _configured_path_style()
    return {
        "registry_found": _TTS_REGISTRY_PATH is not None,
        "registry_path": str(_TTS_REGISTRY_PATH) if _TTS_REGISTRY_PATH else None,
        "app_dir": str(_TTS_APP_DIR) if _TTS_APP_DIR else None,
        "app_dir_source": _TTS_APP_DIR_SOURCE or None,
        "app_dir_candidates": list(_TTS_APP_DIR_CANDIDATES),
        "known_paths": _configured_known_paths(),
        "registry_disabled": _env_flag("VME_TTS_DISABLE_REGISTRY"),
        "base_url": DEFAULT_BASE_URL,
        "base_url_local": _BASE_URL_IS_LOCAL,
        "server_path_style": path_style or ("wsl" if _server_looks_wsl() else "native"),
        "server_path_style_source": "env" if path_style else "auto",
    }


def auth_info() -> dict:
    """Diagnostic snapshot for the frontend â€” never exposes the token."""
    tok = _current_token()
    token_source = "env" if DEFAULT_TOKEN else _token_cache.get("source", "")
    return {
        "base_url": DEFAULT_BASE_URL,
        "token_present": bool(tok),
        "token_source": token_source,
        "token_file": DEFAULT_TOKEN_FILE,
        "discovery": discovery_info(),
    }


# â”€â”€ HTTP helpers (stdlib only) â”€â”€
def _build_url(path: str, query: dict | None = None) -> str:
    if not path.startswith("/"):
        path = "/" + path
    url = DEFAULT_BASE_URL + path
    if query:
        # Filter None â€” urlencode would emit 'k=None'
        clean = {k: v for k, v in query.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean, doseq=True)
    return url


def _token_forwarding_allowed() -> bool:
    """Whether it is safe to attach the API token to the active base URL.

    An explicit env token (VME_TTS_TOKEN) is deliberate trusted config and is
    honored even for a remote server. Any other token â€” the TTS server's local
    api_token file, or one read from the untrusted AppHub registry â€” is only
    ever sent to a local destination, so a hostile registry that redirects the
    base URL can't make the editor exfiltrate the token (audit M36)."""
    if DEFAULT_TOKEN:
        return True
    return _BASE_URL_IS_LOCAL


def _headers(extra: dict | None = None, *, with_auth: bool = True) -> dict:
    h = {"Accept": "application/json"}
    if with_auth:
        tok = _current_token()
        if tok and _token_forwarding_allowed():
            h["X-TTS-API-Token"] = tok
        elif tok:
            log.warning("tts: withholding API token from non-local base URL %s", DEFAULT_BASE_URL)
    if extra:
        h.update(extra)
    return h


def _raise_for_response(resp_status: int, body_bytes: bytes, url: str) -> None:
    """Common error mapping for non-2xx responses."""
    if 200 <= resp_status < 300:
        return
    # Provider response bodies can contain echoed narration or provider-local
    # credentials.  They are intentionally not retained in jobs/logs.
    body = f"<provider-response-omitted:{len(body_bytes)} bytes>"
    msg = redact_text(f"TTS {resp_status} {url} ({body})", max_chars=512)
    if resp_status == 401:
        raise TtsAuthError(msg, resp_status, body)
    raise TtsServerError(msg, resp_status, body)


def _do_request(
    method: str,
    path: str,
    *,
    query: dict | None = None,
    json_body: Any = None,
    raw_body: bytes | None = None,
    headers: dict | None = None,
    timeout: float = HTTP_TIMEOUT_SECS,
    max_response_bytes: int = TTS_MAX_CONTROL_RESPONSE_BYTES,
    deadline: float | None = None,
    cancel: Any = None,
) -> tuple[int, bytes, dict]:
    """Single-shot HTTP request. Returns (status, body_bytes, response_headers).

    Doesn't raise on non-2xx â€” caller decides (some endpoints use 404 as
    a meaningful "no SRT yet" signal). Does raise TtsUnreachable when
    the connection itself fails.
    """
    url = _build_url(path, query)
    h = _headers(headers)
    data: bytes | None = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    elif raw_body is not None:
        data = raw_body
    if data is not None and len(data) > TTS_MAX_CONTROL_REQUEST_BYTES:
        raise TtsServerError(
            f"TTS control request is {len(data)} bytes; limit is {TTS_MAX_CONTROL_REQUEST_BYTES}",
            413,
        )
    if _cancel_is_set(cancel):
        raise TtsServerError("TTS request cancelled before connection", 409)
    timeout_value = max(0.05, float(timeout))
    effective_deadline = (
        float(deadline)
        if deadline is not None
        else time.monotonic() + timeout_value
    )
    if effective_deadline is not None:
        remaining = effective_deadline - time.monotonic()
        if remaining <= 0:
            raise TtsServerError("TTS request deadline expired", 504)
        timeout_value = min(timeout_value, max(0.05, remaining))
    req = urllib.request.Request(url, data=data, method=method.upper(), headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout_value) as resp:
            body = _read_response_bounded(
                resp,
                max_bytes=max_response_bytes,
                deadline=effective_deadline,
                cancel=cancel,
            )
            return resp.status, body, dict(resp.headers)
    except urllib.error.HTTPError as e:
        with contextlib.closing(e):
            try:
                body = _read_response_bounded(
                    e,
                    max_bytes=min(max_response_bytes, 64 * 1024),
                    deadline=effective_deadline,
                    cancel=cancel,
                )
            except TtsServerError as read_error:
                if read_error.status in (409, 504):
                    raise
                body = b""
            except Exception:
                body = b""
        return e.code, body, dict(getattr(e, "headers", {}) or {})
    except urllib.error.URLError as e:
        raise TtsUnreachable(
            f"TTS server unreachable at {DEFAULT_BASE_URL}: {e}", 0, ""
        ) from e
    except (TimeoutError, OSError) as e:
        raise TtsUnreachable(
            f"TTS server timed out at {DEFAULT_BASE_URL}: {e}", 0, ""
        ) from e


def _request_json(method: str, path: str, **kw) -> Any:
    """Convenience wrapper that JSON-decodes a 2xx response and raises on
    everything else."""
    status, body, _hdrs = _do_request(method, path, **kw)
    if status == 401 and not DEFAULT_TOKEN:
        _invalidate_token_cache()
        status, body, _hdrs = _do_request(method, path, **kw)
    _raise_for_response(status, body, path)
    if not body:
        return None
    try:
        return json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as e:
        raise TtsServerError(
            f"TTS returned malformed JSON from {path}: {e}", status,
            f"<provider-response-omitted:{len(body)} bytes>")


def _server_looks_wsl() -> bool:
    """Return True when the peer TTS server is running inside WSL/Linux.

    The video editor may be native Windows while the TTS companion remains a
    WSL app. In that case local delivery paths must be sent as /mnt/<drive>/...
    even though this process scans the resulting files through E:\\...
    """
    path_style = _configured_path_style()
    if path_style:
        return path_style == "wsl"
    if _is_wsl():
        return True
    if not isinstance(_TTS_REGISTRY, dict):
        return False
    app_dir = str(_TTS_REGISTRY.get("app_dir") or "").strip().replace("\\", "/")
    if app_dir.startswith(("/mnt/", "/opt/", "/home/")):
        return True
    endpoints = _TTS_REGISTRY.get("endpoints") or {}
    return isinstance(endpoints, dict) and any(
        str(key).startswith("wsl_") and str(value or "").strip()
        for key, value in endpoints.items()
    )


def _server_visible_path(path: Path) -> str:
    """Path string to send to the TTS server for filesystem delivery."""
    resolved = str(path.resolve())
    if os.name != "nt" or not _server_looks_wsl():
        return resolved
    raw = resolved
    if raw.startswith("\\\\?\\"):
        raw = raw[4:]
    if raw.lower().startswith("\\\\?\\unc\\") or raw.startswith("\\\\"):
        log.warning("tts: cannot translate UNC path for WSL delivery: %s", resolved)
        return resolved
    m = _WIN_ABS_RE.match(raw)
    if not m:
        return resolved
    drive = m.group(1).lower()
    rest = m.group(2).replace("\\", "/")
    return f"/mnt/{drive}/{rest}"


def _download(
    path: str,
    dest: Path,
    *,
    timeout: float = DOWNLOAD_TIMEOUT_SECS,
    max_bytes: int = TTS_MAX_AUDIO_BYTES,
    deadline: float | None = None,
    cancel: Any = None,
    validate_audio: bool = False,
) -> Path:
    """Stream a server endpoint to a local file. Used as the fallback when
    ``deliver_to`` isn't honored or for re-fetching artifacts by hand."""
    url = _build_url(path)
    req = urllib.request.Request(url, method="GET", headers=_headers())
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        if _cancel_is_set(cancel):
            raise TtsServerError("TTS download cancelled", 409)
        free = shutil.disk_usage(dest.parent).free
        if free < TTS_MIN_FREE_BYTES + min(max_bytes, TTS_MAX_AUDIO_BYTES):
            raise TtsServerError("not enough free space for TTS output", 507)
        timeout_value = max(0.05, float(timeout))
        effective_deadline = (
            float(deadline)
            if deadline is not None
            else time.monotonic() + timeout_value
        )
        if effective_deadline is not None:
            remaining = effective_deadline - time.monotonic()
            if remaining <= 0:
                raise TtsServerError("TTS download deadline expired", 504)
            timeout_value = min(timeout_value, max(0.05, remaining))
        with urllib.request.urlopen(req, timeout=timeout_value) as resp, open(tmp, "wb") as out:
            if not (200 <= resp.status < 300):
                raise TtsServerError(f"download {path} â†’ HTTP {resp.status}", resp.status)
            declared = _response_content_length(resp.headers)
            if declared is not None and declared > max_bytes:
                raise TtsServerError(
                    f"TTS output declares {declared} bytes; limit is {max_bytes}", 413)
            written = 0
            while True:
                if _cancel_is_set(cancel):
                    raise TtsServerError("TTS download cancelled", 409)
                if time.monotonic() >= effective_deadline:
                    raise TtsServerError("TTS download exceeded its deadline", 504)
                reader = getattr(resp, "read1", None)
                if not callable(reader):
                    reader = resp.read
                chunk = reader(min(1 << 16, max_bytes + 1 - written))
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise TtsServerError(f"TTS output exceeded {max_bytes} bytes", 413)
                out.write(chunk)
            if declared is not None and written != declared:
                raise TtsServerError(
                    f"TTS output was truncated ({written}/{declared} bytes)", 502)
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(dest)
        if validate_audio:
            try:
                validate_audio_file(dest, max_bytes=max_bytes)
            except Exception:
                # Never publish a malformed final artifact merely because its
                # transfer itself completed successfully.
                with contextlib.suppress(OSError):
                    dest.unlink(missing_ok=True)
                raise
        return dest
    except urllib.error.HTTPError as e:
        with contextlib.closing(e):
            try:
                body = _read_response_bounded(
                    e, max_bytes=64 * 1024,
                    deadline=effective_deadline, cancel=cancel)
            except TtsServerError as read_error:
                if read_error.status in (409, 504):
                    raise
                body = b""
            except Exception:
                body = b""
        raise TtsServerError(
            f"download {path}: HTTP {e.code}", e.code,
            f"<provider-response-omitted:{len(body)} bytes>")
    except urllib.error.URLError as e:
        raise TtsUnreachable(f"download {path}: {e}", 0, "") from e
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass


def _post_multipart(path: str, fields: dict[str, str], files: dict[str, tuple[str, bytes, str]]) -> Any:
    """Stdlib multipart/form-data POST. ``files`` values are
    ``(filename, content_bytes, content_type)``."""
    boundary = "----vme-tts-" + uuid.uuid4().hex
    parts: list[bytes] = []
    crlf = b"\r\n"
    bnd = ("--" + boundary).encode("ascii")
    for k, v in fields.items():
        if v is None:
            continue
        parts.append(bnd)
        parts.append(f'Content-Disposition: form-data; name="{k}"'.encode("utf-8"))
        parts.append(b"")
        parts.append(str(v).encode("utf-8"))
    for k, (fname, content, ctype) in files.items():
        parts.append(bnd)
        parts.append(
            f'Content-Disposition: form-data; name="{k}"; filename="{fname}"'.encode("utf-8"))
        parts.append(f"Content-Type: {ctype or 'application/octet-stream'}".encode("utf-8"))
        parts.append(b"")
        parts.append(content)
    parts.append(("--" + boundary + "--").encode("ascii"))
    parts.append(b"")
    body = crlf.join(parts)
    if len(body) > TTS_MAX_CONTROL_REQUEST_BYTES:
        raise TtsServerError(
            f"TTS multipart request is {len(body)} bytes; limit is {TTS_MAX_CONTROL_REQUEST_BYTES}",
            413,
        )
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    return _request_json("POST", path, raw_body=body, headers=headers,
                         timeout=DOWNLOAD_TIMEOUT_SECS)


# â”€â”€ Health / discovery / config (thin pass-throughs) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def server_alive(*, timeout: float = 4.0) -> dict:
    """Quick aliveness probe with a tight timeout â€” used by the frontend
    setup_status check so the boot doesn't stall on a missing server."""
    try:
        status, body, _ = _do_request("GET", "/health",
                                      headers={"Accept": "application/json"},
                                      timeout=timeout)
        ok = 200 <= status < 300
        info: dict = {"alive": ok, "status": status}
        if ok:
            try:
                info["health"] = json.loads(body.decode("utf-8"))
            except Exception:
                pass
        return info
    except TtsUnreachable as e:
        return {"alive": False, "error": str(e)}


def setup_status() -> dict:
    """Compose the editor-facing TTS rollup without making TTS required."""
    deadline = time.monotonic() + TTS_SETUP_STATUS_TIMEOUT_SECS
    _refresh_discovery()
    info = auth_info()
    discovery = info.get("discovery") or discovery_info()
    installed = bool(discovery.get("app_dir") or discovery.get("registry_found"))
    out: dict[str, Any] = {
        "ready": False,
        "alive": False,
        "installed": installed,
        "status_state": "unknown",
        "status_label": "",
        "token_present": info["token_present"],
        "token_source": info.get("token_source") or "",
        "token_file": info["token_file"],
        "base_url": info["base_url"],
        "discovery": discovery,
        "models": [],
        "ready_models": [],
        "installing": [],
    }
    alive = server_alive(timeout=min(4.0, TTS_SETUP_STATUS_TIMEOUT_SECS))
    out["alive"] = bool(alive.get("alive"))
    if not out["alive"]:
        out["status_state"] = "installed_offline" if installed else "not_found"
        out["status_label"] = (
            "TTS companion is installed but offline"
            if installed else
            "TTS companion app was not found"
        )
        out["error"] = alive.get("error") or f"unreachable at {info['base_url']}"
        return out
    if not info["token_present"]:
        out["status_state"] = "auth_issue"
        out["status_label"] = "TTS companion is online but its API token is missing"
        out["error"] = f"api token missing - expected at {info['token_file']}"
        return out
    try:
        models_payload = _request_json(
            "GET",
            "/api/models",
            timeout=min(5.0, max(0.05, deadline - time.monotonic())),
            deadline=deadline,
        ) or []
        statuses = _request_json(
            "GET",
            "/api/setup/status",
            timeout=min(5.0, max(0.05, deadline - time.monotonic())),
            deadline=deadline,
        ) or {}
    except TtsAuthError as e:
        out["status_state"] = "auth_issue"
        out["status_label"] = "TTS companion rejected the configured API token"
        out["error"] = str(e)
        return out
    except TtsServerError as e:
        out["status_state"] = "server_error"
        out["status_label"] = "TTS companion returned an error"
        out["error"] = str(e)
        out["upstream_status"] = e.status or None
        return out
    models = models_payload.get("models", []) if isinstance(models_payload, dict) else models_payload
    by_id = {}
    if isinstance(statuses, dict):
        status_payload = statuses.get("models", statuses)
        if isinstance(status_payload, dict):
            by_id = {k: v for k, v in status_payload.items() if isinstance(v, (str, dict))}
    elif isinstance(statuses, list):
        for m in statuses:
            if isinstance(m, dict) and m.get("id"):
                by_id[m["id"]] = m
    enriched: list[dict] = []
    ready_ids: list[str] = []
    installing_ids: list[str] = []
    for m in models or []:
        if not isinstance(m, dict):
            continue
        mid = m.get("id")
        if not mid:
            continue
        st = by_id.get(mid)
        if isinstance(st, str):
            state = st
            extra: dict[str, Any] = {}
        elif isinstance(st, dict):
            state = st.get("status") or st.get("state") or "unknown"
            extra = {k: v for k, v in st.items() if k not in ("status", "state")}
        else:
            state = "unknown"
            extra = {}
        row = dict(m)
        row["install_state"] = state
        row.update(extra)
        enriched.append(row)
        if state == "ready":
            ready_ids.append(mid)
        elif state == "installing":
            installing_ids.append(mid)
    out["models"] = enriched
    out["ready_models"] = ready_ids
    out["installing"] = installing_ids
    out["ready"] = bool(ready_ids)
    if out["ready"]:
        out["status_state"] = "online"
        out["status_label"] = "TTS companion connected"
    else:
        out["status_state"] = "model_unavailable"
        out["status_label"] = "TTS companion is online but no model is ready"
        if not out.get("error"):
            out["error"] = "no ready TTS model"
    return out


def list_models() -> list[dict]:
    payload = _request_json("GET", "/api/models") or []
    if isinstance(payload, dict) and isinstance(payload.get("models"), list):
        return payload["models"]
    return payload if isinstance(payload, list) else []


def get_devices() -> Any:
    return _request_json("GET", "/api/devices")


def list_workers() -> Any:
    return _request_json("GET", "/api/workers")


def gpu_placement(model: str, *, device: str = "", estimated_vram_gb: float | None = None,
                  reserve_vram_gb: float = 1.5) -> dict[str, Any]:
    """Pick the smallest live GPU that safely fits a TTS model."""
    model_id = str(model or "").strip()
    models = {str(item.get("id") or ""): item for item in list_models() if isinstance(item, dict)}
    record = models.get(model_id) or {}
    try:
        estimate = float(estimated_vram_gb if estimated_vram_gb is not None else record.get("estimated_vram_gb"))
    except (TypeError, ValueError):
        estimate = -1.0
    reserve = max(1.0, float(reserve_vram_gb or 1.5))
    if estimate == 0:
        return {
            "ok": True,
            "model": model_id,
            "policy": "cpu_model",
            "estimated_model_vram_gb": 0,
            "selected_device": {"id": "cpu", "name": "CPU"},
            "candidates": [],
            "errors": [],
        }
    raw_devices = get_devices() or {}
    devices = raw_devices.get("devices") if isinstance(raw_devices, dict) else []
    required = estimate + reserve if estimate > 0 else 0.0
    candidates = []
    for item in devices if isinstance(devices, list) else []:
        if not isinstance(item, dict) or not str(item.get("id") or "").startswith("cuda:"):
            continue
        free = float(item.get("vram_free_mb") or 0) / 1024.0
        candidates.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "free_vram_gb": round(free, 2),
            "total_vram_gb": round(float(item.get("vram_total_mb") or 0) / 1024.0, 2),
            "fits": bool(required and free >= required),
            "workers": item.get("workers") or [],
        })
    fitting = [item for item in candidates if item["fits"]]
    selected = next((item for item in fitting if item["id"] == device), None) if device else None
    if selected is None and not device:
        selected = min(fitting, key=lambda item: item["free_vram_gb"], default=None)
    return {
        "ok": bool(selected),
        "model": model_id,
        "policy": "preferred_device_else_smallest_safe_fit",
        "model_metadata": record,
        "estimated_model_vram_gb": estimate if estimate >= 0 else None,
        "reserve_vram_gb": reserve,
        "required_free_vram_gb": round(required, 2) if required else None,
        "selected_device": selected,
        "candidates": sorted(candidates, key=lambda item: -item["free_vram_gb"]),
        "errors": (
            [] if selected else
            ["model VRAM estimate is unavailable"] if estimate < 0 else
            [f"no GPU has the required {required:.2f} GB free including reserve"]
        ),
    }


def manage_model(operation: str, *, model: str = "", worker_id: str = "",
                 device: str = "", estimated_vram_gb: float | None = None,
                 reserve_vram_gb: float = 1.5, confirm: bool = False,
                 allow_unknown_vram: bool = False) -> dict[str, Any]:
    if not confirm:
        return {"ok": False, "requires_confirmation": True, "errors": ["confirm=true is required"]}
    if not _BASE_URL_IS_LOCAL:
        return {"ok": False, "errors": ["TTS model management is restricted to a loopback companion"]}
    op = str(operation or "").strip().lower()
    model_id = str(model or "").strip()
    wid = str(worker_id or "").strip()
    if model_id and not re.fullmatch(r"[A-Za-z0-9_.-]+", model_id):
        return {"ok": False, "errors": ["invalid model id"]}
    if wid and not re.fullmatch(r"[A-Za-z0-9_.-]+", wid):
        return {"ok": False, "errors": ["invalid worker id"]}
    placement = None
    if op in {"load", "spawn"}:
        placement = gpu_placement(
            model_id, device=device, estimated_vram_gb=estimated_vram_gb,
            reserve_vram_gb=reserve_vram_gb,
        )
        if not placement.get("ok") and not allow_unknown_vram:
            return {"ok": False, "gpu_placement": placement, "errors": ["GPU placement preflight failed"]}
        if not device and placement.get("selected_device"):
            device = str(placement["selected_device"].get("id") or "")
    try:
        if op == "load" and model_id:
            data = _request_json("POST", f"/api/models/{urllib.parse.quote(model_id)}/load", query={"device": device, "wait": "false"})
        elif op == "unload" and model_id:
            data = _request_json("POST", f"/api/models/{urllib.parse.quote(model_id)}/unload")
        elif op == "spawn" and model_id:
            data = _request_json("POST", "/api/workers/spawn", json_body={"model": model_id, "device": device or None})
        elif op == "stop" and wid:
            data = _request_json("DELETE", f"/api/workers/{urllib.parse.quote(wid)}")
        elif op == "worker_unload" and wid:
            data = _request_json("POST", f"/api/workers/{urllib.parse.quote(wid)}/unload")
        else:
            return {"ok": False, "errors": ["valid operation and model/worker id are required"]}
    except Exception as exc:
        return {"ok": False, "operation": op, "gpu_placement": placement, "errors": [str(exc)]}
    return {"ok": True, "operation": op, "data": data, "gpu_placement": placement}


def get_schema(model: str | None = None) -> Any:
    """Full schema (defaults + ranges + accepted params + tooltips) used
    to drive the dynamic form in the TTS Lab pane."""
    if model:
        return _request_json("GET", f"/api/schema/tts/{urllib.parse.quote(model)}")
    return _request_json("GET", "/api/schema/tts")


def get_capabilities(model: str) -> Any:
    return _request_json("GET", f"/api/tts/{urllib.parse.quote(model)}/capabilities")


def get_config() -> Any:
    """Returns the server's full config blob: models, defaults, fields,
    params, param_overrides, tooltips, profiles, override_map, ports,
    paths. Frontend uses this for tooltip strings + grouping."""
    return _request_json("GET", "/api/config")


def list_builtin_voices(model: str) -> Any:
    return _request_json("GET", f"/api/tts/{urllib.parse.quote(model)}/voices")


def list_voices() -> Any:
    """Uploaded reference voices in VOICE_DIR."""
    return _request_json("GET", "/api/voices")


def upload_voice(local_path: str) -> Any:
    """Push a local audio file to the server's VOICE_DIR so it can be used
    as a reference voice. ``local_path`` is a WSL-side absolute path."""
    p = Path(local_path)
    if not p.is_file():
        raise ValueError(f"voice file not found: {local_path}")
    data = p.read_bytes()
    if len(data) > 50 * 1024 * 1024:
        raise ValueError("voice file exceeds 50 MB (server limit)")
    ctype, _ = mimetypes.guess_type(p.name)
    files = {"file": (p.name, data, ctype or "application/octet-stream")}
    return _post_multipart("/api/voices/upload", fields={}, files=files)


def delete_voice(filename: str) -> Any:
    return _request_json("DELETE", f"/api/voices/{urllib.parse.quote(filename)}")


def rename_voice(filename: str, new_name: str) -> Any:
    return _request_json("POST", f"/api/voices/{urllib.parse.quote(filename)}/rename",
                         json_body={"new_name": new_name})


# â”€â”€ Install â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def install_model(model: str) -> Any:
    """Kick install for a model (or 'all'). The TTS server returns
    immediately â€” progress is observed via setup_status / logs."""
    if not model:
        raise ValueError("model required")
    return _request_json("POST", f"/api/setup/install/{urllib.parse.quote(model)}")


def uninstall_model(model: str) -> Any:
    return _request_json("DELETE", f"/api/setup/{urllib.parse.quote(model)}")


# â”€â”€ Generate (local async job pattern) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
_jobs_lock = threading.Lock()
_jobs: dict[str, dict] = {}
_job_futures: dict[str, Any] = {}
_job_cancel_events: dict[str, threading.Event] = {}
_job_storage_reservations: dict[str, bridge_storage.StorageReservation] = {}
_WATCH_EXECUTOR = BoundedExecutor(
    f"tts-companion-watch-{id(_jobs):x}",
    max_workers=MAX_ACTIVE_TTS_JOBS,
    max_queue=0,
)


def _new_job_id() -> str:
    return "tts_" + uuid.uuid4().hex[:10]


def _job_make(*, model: str, payload_snapshot: dict) -> dict:
    """Local job record. ``server_job_id`` filled in once the submit call
    returns; until then we're in 'submitting'."""
    return {
        "id": _new_job_id(),
        "status": "submitting",   # submitting | running | done | error | cancelled
        "state": "queued",
        "terminal": False,
        "model": model,
        "server_job_id": None,
        "phase": "queued",
        "message": "",
        "chunks_completed": 0,
        "total_chunks": 0,
        "item": None,
        "audio_path": None,
        "srt_path": None,
        "timing_path": None,
        "words": None,
        "language": None,
        "duration": 0.0,
        "error": None,
        "params": payload_snapshot,
        "started_at": time.time(),
        "ended_at": 0.0,
    }


def _job_set(job_id: str, **changes) -> None:
    reservation = None
    cleanup_delivery = False
    with _jobs_lock:
        j = _jobs.get(job_id)
        if not j:
            return
        current_status = str(j.get("status") or "")
        requested_status = str(changes.get("status") or current_status)
        if current_status in _TTS_TERMINAL and requested_status != current_status:
            return
        for key, value in changes.items():
            j[key] = bounded_payload(
                value,
                max_bytes=96 * 1024 if key in {"item", "words"} else 48 * 1024,
            )
        if j.get("status") in _TTS_TERMINAL:
            j["ended_at"] = float(j.get("ended_at") or time.time())
            j["params"] = bounded_payload(j.get("params") or {}, max_bytes=32 * 1024)
        lifecycle_state = {
            "submitting": "queued",
            "running": "running",
            "cancel_requested": "cancel-requested",
            "done": "succeeded",
            "error": "failed",
            "cancelled": "canceled",
        }.get(str(j.get("status") or ""), "running")
        j["state"] = lifecycle_state
        j["terminal"] = lifecycle_state in {"succeeded", "failed", "canceled"}
        if j["terminal"]:
            reservation = _job_storage_reservations.pop(job_id, None)
            cleanup_delivery = str(j.get("status") or "") != "done"
    if cleanup_delivery:
        _cleanup_failed_delivery(job_id)
    if reservation is not None:
        reservation.release()


_TTS_TERMINAL = ("done", "cancelled", "error")


def _cleanup_failed_delivery(job_id: str) -> None:
    if not re.fullmatch(r"tts_[0-9a-f]{10}", str(job_id or "")):
        return
    path = OUT_DIR / job_id
    try:
        is_junction = getattr(path, "is_junction", None)
        if path.is_symlink() or bool(is_junction and is_junction()):
            return
        resolved = path.resolve()
        resolved.relative_to(OUT_DIR.resolve())
        if resolved != OUT_DIR.resolve() and not resolved.is_symlink():
            shutil.rmtree(resolved, ignore_errors=True)
    except (OSError, ValueError):
        return


def _reap_jobs_locked() -> None:
    now = time.time()
    done_cutoff = now - JOB_TTL_SECONDS
    stuck_cutoff = now - MAX_GENERATE_WAIT_SECS
    stale = []
    for jid, j in _jobs.items():
        status = j.get("status")
        if status in _TTS_TERMINAL:
            if j.get("ended_at", 0.0) < done_cutoff:
                stale.append(jid)
        else:
            # Preserve truthful state until the watcher has actually stopped.
            # A stale active row is marked cancel-requested; dropping it would
            # hide upstream work that can still be running.
            started = j.get("started_at") or 0.0
            if started and started < stuck_cutoff:
                j["status"] = "cancel_requested"
                j["phase"] = "timing_out"
                j["error"] = "job exceeded local wall-clock budget; cancellation requested"
    remaining = [
        jid for jid, job in _jobs.items()
        if job.get("status") in _TTS_TERMINAL and jid not in set(stale)
    ]
    remaining.sort(key=lambda jid: float(_jobs[jid].get("ended_at") or 0.0))
    if len(remaining) > MAX_RETAINED_TTS_JOBS:
        stale.extend(remaining[:-MAX_RETAINED_TTS_JOBS])
    for jid in stale:
        _jobs.pop(jid, None)
        _job_cancel_events.pop(jid, None)
        future = _job_futures.get(jid)
        if future is None or future.done():
            _job_futures.pop(jid, None)


def get_job(job_id: str) -> dict | None:
    """Snapshot of a local job. ``deepcopy`` so the caller can't mutate
    our internal state by accident."""
    with _jobs_lock:
        _reap_jobs_locked()
        j = _jobs.get(job_id)
        if not j:
            return None
        out = copy.deepcopy(j)
        out["lifecycle"] = standardize_job_snapshot(out)
        return out


def list_jobs() -> list[dict]:
    with _jobs_lock:
        _reap_jobs_locked()
        rows = []
        for job in _jobs.values():
            out = copy.deepcopy(job)
            out["lifecycle"] = standardize_job_snapshot(out)
            rows.append(out)
        return rows


# Snapshot fields kept on the local job for the frontend. We don't keep
# the raw text (could be long) â€” just the knobs that affect generation.
_SAFE_PARAM_KEYS = (
    "voice", "reference_audio_name", "language", "mode",
    "device", "output_format", "speed", "temperature", "repetition_penalty",
    "top_p", "top_k", "cfg_scale", "exaggeration", "cfg_weight",
    "waveform_temperature", "seed", "nfe_step", "pitch", "volume",
    "speaker_idx", "de_reverb", "de_ess",
    "skip_post_process", "auto_retry", "verify_whisper", "whisper_model",
    "tolerance", "generate_srt", "srt_words_per_line", "srt_size",
    "inter_pause_sec", "front_pad_sec", "padding_sec", "trim_db",
    "min_silence_ms", "front_protect_ms", "end_protect_ms", "clipping",
    "lufs",
)


def _safe_snapshot(payload: dict) -> dict:
    snap = {k: payload[k] for k in _SAFE_PARAM_KEYS if k in payload}
    text = payload.get("text") or ""
    if isinstance(text, str):
        snap["text_len"] = len(text)
    for key in ("reference_text", "voice_description"):
        value = payload.get(key)
        if isinstance(value, str):
            snap[f"{key}_len"] = len(value)
    return snap


def _build_payload(*, text: str, params: dict, deliver_dir: Path,
                   generate_srt: bool, srt_words_per_line: int, srt_size: str) -> dict:
    """Compose the PipelineTTSRequest body. ``params`` is the user-supplied
    knob bag from the UI â€” we merge it over the SRT/deliver fields, then
    overwrite the bits that are ours to set (so a stray user-supplied
    ``deliver_to`` can't trick the server into writing elsewhere).
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text required (non-empty string)")
    if len(text) > TTS_MAX_TEXT_CHARS:
        raise ValueError(
            f"text has {len(text)} characters; limit is {TTS_MAX_TEXT_CHARS}")
    body: dict[str, Any] = {"text": text}
    if isinstance(params, dict):
        for k, v in params.items():
            if k in ("deliver_to", "save_path", "text"):
                continue   # owned by us / already set
            if v is None:
                continue
            body[k] = v
    # Server expects an absolute path under a safe root. cache/generated/tts
    # is owned by the editor; the server will copy final audio + SRT +
    # timing.json here and purge its work dir.
    body["deliver_to"] = _server_visible_path(deliver_dir)
    if generate_srt:
        body["generate_srt"] = True
        body["srt_words_per_line"] = max(1, min(20, int(srt_words_per_line or 3)))
        if srt_size:
            body["srt_size"] = srt_size
    return body


def _scan_delivery(deliver_dir: Path) -> dict:
    """Find the audio + optional SRT + timing JSON the server dropped into
    deliver_dir. The server names files based on its own job id, so we
    discover by extension rather than guessing names.
    """
    audio: Path | None = None
    srt: Path | None = None
    timing: Path | None = None
    files: list[Path] = []
    errors: list[str] = []
    visited = 0
    truncated = False
    direct_walk = bridge_storage.WalkState()
    files.extend(
        path for path, is_dir in bridge_storage.bounded_walk(
            deliver_dir,
            direct_walk,
            max_entries=TTS_DELIVERY_SCAN_MAX_ENTRIES,
            recursive=False,
        )
        if not is_dir
    )
    visited += direct_walk.visited
    truncated = direct_walk.truncated
    errors.extend(direct_walk.errors)
    try:
        prefix = deliver_dir.name.lower()
        remaining = TTS_DELIVERY_SCAN_MAX_ENTRIES - visited
        if remaining <= 0:
            truncated = True
        else:
            parent_walk = bridge_storage.WalkState()
            for p, is_dir in bridge_storage.bounded_walk(
                deliver_dir.parent,
                parent_walk,
                max_entries=remaining,
                recursive=False,
            ):
                if not is_dir and p.stem.lower().startswith(prefix):
                    files.append(p)
            visited += parent_walk.visited
            truncated = truncated or parent_walk.truncated
            errors.extend(parent_walk.errors)
    except (OSError, ValueError) as exc:
        errors.append(str(exc))
    for p in sorted(set(files), key=lambda item: str(item).casefold()):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext in KNOWN_AUDIO_EXTS and audio is None:
            audio = p
        elif ext == ".srt" and srt is None:
            srt = p
        elif (ext == ".json"
              and ("timing" in p.stem.lower() or p.stem.lower().endswith("_timing"))
              and timing is None):
            timing = p
    if truncated or errors:
        log.warning(
            "tts: delivery scan incomplete for %s (visited=%d, truncated=%s, errors=%d)",
            deliver_dir, visited, truncated, len(errors),
        )
    return {
        "audio": audio,
        "srt": srt,
        "timing": timing,
        "truncated": truncated,
        "errors": errors[:20],
    }


def _job_requested_srt(local_job_id: str) -> bool:
    with _jobs_lock:
        j = _jobs.get(local_job_id) or {}
        params = j.get("params") or {}
        return bool(params.get("generate_srt"))


def _fetch_sidecars(
    server_job_id: str,
    deliver_dir: Path,
    found: dict,
    *,
    cancel: Any = None,
    deadline: float | None = None,
) -> tuple[Path | None, Path | None]:
    """Return SRT/timing files, pulling them from HTTP if delivery is late.

    The TTS server can mark audio complete before Whisper has finished and
    copied subtitle sidecars. Keep this helper quiet on 404 because that is
    the normal "not ready yet" signal while a subtitle job is catching up.
    """
    srt = found["srt"]
    timing = found["timing"]
    if srt is None:
        try:
            dst = deliver_dir / f"{server_job_id}.srt"
            _download(
                f"/api/jobs/{urllib.parse.quote(server_job_id)}/srt",
                dst,
                timeout=min(5.0, HTTP_TIMEOUT_SECS),
                max_bytes=TTS_MAX_CONTROL_RESPONSE_BYTES,
                cancel=cancel,
                deadline=deadline,
            )
            srt = dst
        except TtsServerError as e:
            if e.status != 404:
                log.info("tts: srt fetch skipped (%s): %s", server_job_id, e)
    if timing is None:
        try:
            dst = deliver_dir / f"{server_job_id}_timing.json"
            _download(
                f"/api/jobs/{urllib.parse.quote(server_job_id)}/srt/timing",
                dst,
                timeout=min(5.0, HTTP_TIMEOUT_SECS),
                max_bytes=TTS_MAX_CONTROL_RESPONSE_BYTES,
                cancel=cancel,
                deadline=deadline,
            )
            timing = dst
        except TtsServerError as e:
            if e.status != 404:
                log.info("tts: timing fetch skipped (%s): %s", server_job_id, e)
    return srt, timing


def _bounded_sidecar(path: Path | None, label: str) -> Path | None:
    if path is None:
        return None
    try:
        size = int(path.stat().st_size)
        if 0 < size <= TTS_MAX_CONTROL_RESPONSE_BYTES:
            return path
        log.warning(
            "tts: rejecting %s sidecar outside 1..%s bytes (%s)",
            label,
            TTS_MAX_CONTROL_RESPONSE_BYTES,
            size,
        )
    except OSError as exc:
        log.info("tts: %s sidecar unavailable (%s): %s", label, path, exc)
    try:
        path.resolve().relative_to(OUT_DIR.resolve())
        path.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
    return None


def _wait_for_requested_sidecars(
    local_job_id: str,
    server_job_id: str,
    deliver_dir: Path,
    *,
    deadline: float | None = None,
) -> tuple[Path | None, Path | None]:
    with _jobs_lock:
        cancel_event = _job_cancel_events.get(local_job_id)
    found = _scan_delivery(deliver_dir)
    found["srt"] = _bounded_sidecar(found.get("srt"), "SRT")
    found["timing"] = _bounded_sidecar(found.get("timing"), "timing")
    sidecar_deadline = time.monotonic() + SRT_SIDECAR_WAIT_SECS
    if deadline is not None:
        sidecar_deadline = min(sidecar_deadline, deadline)
    srt, timing = _fetch_sidecars(
        server_job_id,
        deliver_dir,
        found,
        cancel=cancel_event,
        deadline=min(sidecar_deadline, time.monotonic() + 5.0),
    )
    srt = _bounded_sidecar(srt, "SRT")
    timing = _bounded_sidecar(timing, "timing")
    if not _job_requested_srt(local_job_id) or (srt and timing):
        return srt, timing
    if cancel_event is not None and cancel_event.is_set():
        return srt, timing

    _job_set(
        local_job_id,
        status="running",
        phase="awaiting_subtitles",
        message="waiting for subtitle sidecars",
    )
    while time.monotonic() < sidecar_deadline:
        if cancel_event is not None and cancel_event.wait(SRT_SIDECAR_POLL_SECS):
            return srt, timing
        if cancel_event is None:
            time.sleep(SRT_SIDECAR_POLL_SECS)
        found = _scan_delivery(deliver_dir)
        found["srt"] = _bounded_sidecar(found.get("srt"), "SRT")
        found["timing"] = _bounded_sidecar(found.get("timing"), "timing")
        srt, timing = _fetch_sidecars(
            server_job_id,
            deliver_dir,
            found,
            cancel=cancel_event,
            deadline=min(
                sidecar_deadline,
                time.monotonic() + min(
                    5.0, max(0.05, sidecar_deadline - time.monotonic())),
            ),
        )
        srt = _bounded_sidecar(srt, "SRT")
        timing = _bounded_sidecar(timing, "timing")
        if srt and timing:
            return srt, timing

    log.warning(
        "tts: subtitle sidecars did not arrive before timeout (%s)",
        server_job_id,
    )
    return srt, timing


def _audio_codec_for_ext(ext: str) -> str:
    return {
        ".wav":  "pcm_s16le",
        ".mp3":  "mp3",
        ".ogg":  "vorbis",
        ".flac": "flac",
        ".m4a":  "aac",
    }.get(ext.lower(), "")


def _try_get_output_info(
    server_job_id: str,
    *,
    cancel: Any = None,
    deadline: float | None = None,
) -> dict:
    """Pull the server's audio metadata view: sample_rate, channels,
    frames, duration_sec, format, size_bytes. Best-effort â€” duration is
    the field we care about and we fall back gracefully if missing."""
    try:
        return _request_json(
            "GET",
            f"/api/jobs/{urllib.parse.quote(server_job_id)}/output/info",
            timeout=5.0,
            cancel=cancel,
            deadline=deadline,
        ) or {}
    except TtsServerError as e:
        log.info("tts: output/info failed (%s): %s", server_job_id, e)
        return {}


def _local_audio_info(path: Path) -> dict:
    if path.suffix.lower() != ".wav":
        return {}
    try:
        with wave.open(str(path), "rb") as w:
            frames = w.getnframes()
            rate = w.getframerate()
            channels = w.getnchannels()
            duration = (frames / float(rate)) if rate else 0.0
            return {
                "duration_sec": duration,
                "sample_rate": rate,
                "channels": channels,
            }
    except Exception as e:
        log.info("tts: local audio info failed (%s): %s", path, e)
        return {}


def _read_timing_json(path: Path | None) -> dict | None:
    if not path or not path.is_file():
        return None
    try:
        size = int(path.stat().st_size)
        if size <= 0 or size > TTS_MAX_CONTROL_RESPONSE_BYTES:
            raise ValueError(
                f"timing sidecar size {size} exceeds its "
                f"{TTS_MAX_CONTROL_RESPONSE_BYTES}-byte contract")
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning("tts: timing JSON parse failed (%s): %s", path, e)
        return None
    if not isinstance(data, dict):
        return None
    return {
        "words":    data.get("words") or [],
        "text":     data.get("text") or "",
        "language": data.get("language") or "",
    }


_SRT_TS_RE = re.compile(
    r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)"
)


def parse_srt(path: str | Path) -> list[dict]:
    """Minimal SRT â†’ cues parser. Returns ``[{start, end, text}, â€¦]`` with
    times in seconds. Skips malformed cues quietly rather than aborting
    the whole import.

    Standalone function (not used by generate_async itself) â€” exposed so
    the frontend route can ask us to re-parse a previously generated
    .srt without rerunning the model.
    """
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"srt not found: {p}")
    size = int(p.stat().st_size)
    if size <= 0 or size > TTS_MAX_CONTROL_RESPONSE_BYTES:
        raise ValueError(
            f"SRT size {size} is outside its "
            f"1..{TTS_MAX_CONTROL_RESPONSE_BYTES} byte contract")
    raw = p.read_text(encoding="utf-8", errors="replace")
    cues: list[dict] = []
    for block in re.split(r"\r?\n\r?\n", raw.strip()):
        lines = [ln for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        # First line is usually the cue index; if it's not a timestamp,
        # skip it. Some SRTs omit the index â€” handle both shapes.
        ts_line = lines[0] if "-->" in lines[0] else (lines[1] if len(lines) > 1 else "")
        m = _SRT_TS_RE.search(ts_line)
        if not m:
            continue
        # Everything after the timestamp line is cue text â€” strip the
        # optional index line up front.
        text_lines = lines[2:] if "-->" in lines[1] else lines[1:]
        text = "\n".join(text_lines).strip()
        if not text:
            continue
        g = m.groups()
        h1, m1, s1 = int(g[0]), int(g[1]), int(g[2])
        h2, m2, s2 = int(g[4]), int(g[5]), int(g[6])
        # Scale the fractional component by digit count, not a fixed /1000, so
        # a 1- or 2-digit fraction (",5" / ".50") isn't mistimed. (Audit L7)
        f1, f2 = g[3], g[7]
        start = h1 * 3600 + m1 * 60 + s1 + int(f1) / (10 ** len(f1))
        end = h2 * 3600 + m2 * 60 + s2 + int(f2) / (10 ** len(f2))
        if end <= start:
            continue
        cues.append({"start": start, "end": end, "text": text})
    return cues


# â”€â”€ Submission + watcher â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def _submit_to_server(
    model: str,
    body: dict,
    *,
    timeout: float = HTTP_TIMEOUT_SECS,
    deadline: float | None = None,
    cancel: Any = None,
) -> str:
    """POST /api/tts/{model}/submit and return the server job_id.

    Maps a few TTS-server status codes to dedicated error types so the
    bridge route layer can surface clean status codes to the frontend.
    """
    if not model:
        raise ValueError("model required")
    status, raw, _hdrs = _do_request(
        "POST", f"/api/tts/{urllib.parse.quote(model)}/submit",
        json_body=body,
        timeout=timeout,
        deadline=deadline,
        cancel=cancel,
    )
    if status == 412:
        raise TtsServerError(
            "TTS model not installed yet â€” run install first",
            status, f"<provider-response-omitted:{len(raw)} bytes>")
    if status == 409:
        raise TtsServerError(
            "TTS server busy â€” another job is in flight", status,
            f"<provider-response-omitted:{len(raw)} bytes>")
    _raise_for_response(status, raw, "submit")
    try:
        out = json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise TtsServerError(f"bad submit response: {e}", status)
    server_job_id = out.get("job_id") if isinstance(out, dict) else None
    if not server_job_id:
        raise TtsServerError("TTS submit response omitted job_id", status)
    return server_job_id


def _watch_job(
    local_job_id: str,
    server_job_id: str,
    model: str,
    deliver_dir: Path,
    timeout: float,
) -> None:
    # Reservation markers protect the directory across processes; the lease
    # closes the smaller in-process window between terminal publication and
    # the watcher returning.
    with bridge_storage.active_path_lease(
        f"tts-companion:{local_job_id}", (deliver_dir,)
    ):
        _watch_job_impl(local_job_id, server_job_id, model, deliver_dir, timeout)


def _watch_job_impl(
    local_job_id: str,
    server_job_id: str,
    model: str,
    deliver_dir: Path,
    timeout: float,
) -> None:
    """Background thread: poll the server's job manifest, mirror status
    into the local job dict, and on terminal-success register the result.

    We poll rather than open SSE â€” fewer moving parts, no long-lived
    connection to keep alive across HTTP restarts, and the cost is
    negligible at POLL_INTERVAL_SECS (server work dwarfs the poll).
    """
    deadline = time.monotonic() + max(5.0, min(MAX_GENERATE_WAIT_SECS, float(timeout)))
    poll_errors = 0
    try:
        while True:
            if time.monotonic() > deadline:
                cancellation_confirmed = False
                with contextlib.suppress(Exception):
                    response = _request_json(
                        "POST",
                        f"/api/tts/{urllib.parse.quote(model)}/cancel",
                        json_body={"job_id": server_job_id},
                        timeout=0.75,
                    )
                    upstream_state = str(
                        (response or {}).get("status")
                        if isinstance(response, dict) else ""
                    ).strip().lower()
                    cancellation_confirmed = upstream_state in ("cancelled", "canceled")
                if cancellation_confirmed:
                    _job_set(
                        local_job_id,
                        status="error",
                        phase="timeout-stopped",
                        error=f"job timed out after {timeout:.1f}s; upstream work stopped",
                        ended_at=time.time(),
                    )
                else:
                    _job_set(
                        local_job_id,
                        status="cancel_requested",
                        phase="timeout-cancel-pending",
                        error=(
                            f"job timed out after {timeout:.1f}s; "
                            "upstream cancellation is not yet confirmed"
                        ),
                    )
                return
            with _jobs_lock:
                j = _jobs.get(local_job_id)
                if not j:
                    return
                current_status = str(j.get("status") or "")
                if current_status == "cancelled":
                    return
            try:
                manifest = _request_json(
                    "GET",
                    f"/api/jobs/{urllib.parse.quote(server_job_id)}",
                    timeout=min(5.0, max(0.05, deadline - time.monotonic())),
                    deadline=deadline,
                ) or {}
            except TtsServerError as e:
                # Transient lookup failure â€” give the server a moment.
                # If it keeps failing we'll trip the deadline.
                poll_errors += 1
                log.warning("tts: poll error (%s): %s", server_job_id, e)
                if e.status == 404 and poll_errors >= 3:
                    if _scan_delivery(deliver_dir).get("audio"):
                        _finalize_success(
                            local_job_id,
                            server_job_id,
                            {"status": "completed", "message": "artifact delivered"},
                            deliver_dir,
                            deadline=deadline,
                        )
                        return
                    _job_set(
                        local_job_id,
                        status="error",
                        phase="lost",
                        error="upstream TTS job disappeared before completion",
                        ended_at=time.time(),
                    )
                    return
                if poll_errors >= 20:
                    if _scan_delivery(deliver_dir).get("audio"):
                        _finalize_success(
                            local_job_id,
                            server_job_id,
                            {"status": "completed", "message": "artifact delivered"},
                            deliver_dir,
                            deadline=deadline,
                        )
                        return
                    _job_set(
                        local_job_id,
                        status="error",
                        phase="poll_error",
                        error=f"upstream TTS polling failed repeatedly: {e}",
                        ended_at=time.time(),
                    )
                    return
                with _jobs_lock:
                    wait_event = _job_cancel_events.get(local_job_id)
                if wait_event is not None:
                    if wait_event.is_set():
                        time.sleep(0.1)
                    else:
                        wait_event.wait(POLL_INTERVAL_SECS * 2)
                else:
                    time.sleep(POLL_INTERVAL_SECS * 2)
                continue
            poll_errors = 0
            srv_status = (manifest.get("status") or "").lower()
            chunks_done = int(manifest.get("chunks_completed") or 0)
            total_chunks = int(manifest.get("total_chunks") or 0)
            phase = re.sub(
                r"[^a-z0-9._-]+", "-",
                str(manifest.get("phase") or manifest.get("status") or "running").lower(),
            ).strip("-")[:48] or "running"
            changes = {
                "phase": "cancelling" if current_status == "cancel_requested" else str(phase),
                "chunks_completed": chunks_done,
                "total_chunks": total_chunks,
                "message": "upstream cancellation pending" if current_status == "cancel_requested" else "TTS provider is running",
            }
            if current_status != "cancel_requested":
                changes["status"] = "running"
            _job_set(local_job_id, **changes)
            if srv_status in ("completed", "done", "success"):
                _finalize_success(
                    local_job_id,
                    server_job_id,
                    manifest,
                    deliver_dir,
                    deadline=deadline,
                )
                return
            if srv_status in ("failed", "error"):
                _job_set(
                    local_job_id, status="error",
                    error="upstream TTS job failed (provider response omitted)",
                    ended_at=time.time())
                return
            if srv_status in ("cancelled", "canceled"):
                _job_set(local_job_id, status="cancelled",
                         ended_at=time.time())
                return
            with _jobs_lock:
                wait_event = _job_cancel_events.get(local_job_id)
            if wait_event is not None:
                if wait_event.is_set():
                    time.sleep(0.1)
                else:
                    wait_event.wait(POLL_INTERVAL_SECS)
            else:
                time.sleep(POLL_INTERVAL_SECS)
    except Exception as e:
        log.error("tts: watcher crashed (%s): %s", local_job_id, e, exc_info=True)
        _job_set(local_job_id, status="error",
                 error=f"watcher: {e}", ended_at=time.time())


def _finalize_success(
    local_job_id: str,
    server_job_id: str,
    manifest: dict,
    deliver_dir: Path,
    *,
    deadline: float | None = None,
) -> None:
    """On terminal-success: find the audio, build the media-item, register
    the ref, optionally fetch SRT + timing if deliver_to didn't drop them."""
    with _jobs_lock:
        cancel_event = _job_cancel_events.get(local_job_id)
    if cancel_event is not None and cancel_event.is_set():
        shutil.rmtree(deliver_dir, ignore_errors=True)
        _job_set(
            local_job_id,
            status="cancelled",
            phase="cancelled",
            message="generation completed while cancellation was pending; output discarded",
            ended_at=time.time(),
        )
        return
    found = _scan_delivery(deliver_dir)
    audio = found["audio"]
    # Fallback: deliver_to may not have been honored for some reason; pull
    # the final audio over HTTP into our dir.
    if audio is None:
        try:
            # Server filename is in the manifest most of the time.
            fname = manifest.get("filename") or f"{server_job_id}.wav"
            ext = Path(fname).suffix or ".wav"
            dst = deliver_dir / f"{server_job_id}{ext}"
            _download(
                f"/api/jobs/{urllib.parse.quote(server_job_id)}/output",
                dst,
                max_bytes=TTS_MAX_AUDIO_BYTES,
                cancel=cancel_event,
                deadline=deadline,
                validate_audio=True,
            )
            audio = dst
            log.info("tts: deliver_to bypassed, downloaded to %s", dst)
        except Exception as e:
            if cancel_event is not None and cancel_event.is_set():
                shutil.rmtree(deliver_dir, ignore_errors=True)
                _job_set(
                    local_job_id,
                    status="cancelled",
                    phase="cancelled",
                    error="generation canceled while retrieving output",
                    ended_at=time.time(),
                )
            else:
                _job_set(local_job_id, status="error",
                         error=f"could not retrieve output: {e}",
                         ended_at=time.time())
            return

    try:
        validate_audio_file(audio, max_bytes=TTS_MAX_AUDIO_BYTES)
    except Exception as e:
        try:
            audio.resolve().relative_to(OUT_DIR.resolve())
            audio.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        shutil.rmtree(deliver_dir, ignore_errors=True)
        _job_set(
            local_job_id,
            status="error",
            phase="validation",
            error=f"generated audio rejected: {e}",
            ended_at=time.time(),
        )
        return

    # SRT + timing can lag behind audio because Whisper post-processing may
    # still be running after the upstream audio job reports completed.
    info = _try_get_output_info(
        server_job_id, cancel=cancel_event, deadline=deadline) or _local_audio_info(audio)

    srt, timing = _wait_for_requested_sidecars(
        local_job_id, server_job_id, deliver_dir, deadline=deadline)

    timing_data = _read_timing_json(timing)
    if cancel_event is not None and cancel_event.is_set():
        shutil.rmtree(deliver_dir, ignore_errors=True)
        _job_set(
            local_job_id,
            status="cancelled",
            phase="cancelled",
            message="generation canceled during finalization; output discarded",
            ended_at=time.time(),
        )
        return

    duration = float(
        info.get("duration_sec")
        or manifest.get("duration_sec")
        or 0.0
    )
    sample_rate = int(info.get("sample_rate") or 0)
    channels = int(info.get("channels") or 0)
    ext = audio.suffix.lower()
    audio_codec = _audio_codec_for_ext(ext)

    meta = {
        "filename": audio.name,
        "size": audio.stat().st_size,
        "duration": duration,
        "width": 0,
        "height": 0,
        "codec": audio_codec,
        "audio_codec": audio_codec,
        "fps": 0,
        "has_audio": True,
        "media_type": "audio",
    }
    ref = register_ref(str(audio.resolve()), meta)
    item = dict(
        meta,
        ref=ref,
        path=str(audio.resolve()),
        original=str(audio.resolve()),
        generated=True,
        source="tts",
        tts_job_id=server_job_id,
        sample_rate=sample_rate,
        channels=channels,
    )

    _job_set(
        local_job_id,
        status="done",
        phase="done",
        item=item,
        audio_path=str(audio.resolve()),
        srt_path=str(srt.resolve()) if srt else None,
        timing_path=str(timing.resolve()) if timing else None,
        words=(timing_data or {}).get("words"),
        language=(timing_data or {}).get("language"),
        duration=duration,
        ended_at=time.time(),
        message="ready",
    )


def generate_async(
    *,
    model: str,
    text: str,
    params: dict | None = None,
    generate_srt: bool = False,
    srt_words_per_line: int = 3,
    srt_size: str = "base",
    timeout: float = MAX_GENERATE_WAIT_SECS,
    deadline: float | None = None,
    cancel: Any = None,
    storage_reserved: bool = False,
) -> dict:
    """Public submit entrypoint. Synchronously submits the job to the TTS
    server, then schedules a watcher on the bounded process-wide watcher pool
    and returns the local job dict immediately. Caller polls via
    :func:`get_job`.

    ``params`` is the free-form knob bag â€” anything in PipelineTTSRequest
    except ``text`` / ``deliver_to`` / ``save_path``. ``skip_post_process``,
    ``de_reverb``, voice-related fields, inference dials, etc. all flow
    through unchanged.
    """
    text = str(text or "").strip()
    if not text:
        raise ValueError("text required")
    if len(text) > TTS_MAX_TEXT_CHARS:
        raise ValueError(f"text has {len(text)} characters; limit is {TTS_MAX_TEXT_CHARS}")
    try:
        timeout = max(5.0, min(MAX_GENERATE_WAIT_SECS, float(timeout)))
    except (TypeError, ValueError, OverflowError):
        timeout = 120.0
    params = dict(params or {})
    snapshot = _safe_snapshot(dict(params, text=text,
                                   generate_srt=generate_srt,
                                   srt_words_per_line=srt_words_per_line,
                                   srt_size=srt_size))
    job = _job_make(model=model, payload_snapshot=snapshot)
    with _jobs_lock:
        _reap_jobs_locked()
        active = sum(1 for j in _jobs.values()
                     if j.get("status") not in _TTS_TERMINAL)
        if active >= MAX_ACTIVE_TTS_JOBS:
            raise RuntimeError(
                f"TTS queue full ({active}/{MAX_ACTIVE_TTS_JOBS} active); "
                "wait for current jobs to finish")
        _jobs[job["id"]] = job
        _job_cancel_events[job["id"]] = threading.Event()

    deliver_dir = OUT_DIR / job["id"]
    if not storage_reserved:
        reservation = bridge_storage.reserve_storage(
            "cache",
            deliver_dir,
            TTS_JOB_STORAGE_BUDGET_BYTES,
            owner=f"tts-companion:{job['id']}",
        )
        try:
            reservation.acquire()
        except bridge_storage.StorageError as exc:
            reservation.release()
            with _jobs_lock:
                _jobs.pop(job["id"], None)
                _job_cancel_events.pop(job["id"], None)
            raise TtsServerError(f"TTS storage budget rejected: {exc}", 507) from exc
        except Exception:
            reservation.release()
            with _jobs_lock:
                _jobs.pop(job["id"], None)
                _job_cancel_events.pop(job["id"], None)
            raise
        with _jobs_lock:
            _job_storage_reservations[job["id"]] = reservation

    try:
        deliver_dir.mkdir(parents=True, exist_ok=True)
        body = _build_payload(
            text=text, params=params, deliver_dir=deliver_dir,
            generate_srt=generate_srt, srt_words_per_line=srt_words_per_line,
            srt_size=srt_size,
        )
    except Exception as exc:
        shutil.rmtree(deliver_dir, ignore_errors=True)
        _job_set(
            job["id"], status="error", phase="preparing",
            error=str(exc), ended_at=time.time(),
        )
        raise
    if _cancel_is_set(cancel):
        shutil.rmtree(deliver_dir, ignore_errors=True)
        _job_set(
            job["id"], status="cancelled", phase="cancelled",
            error="cancelled before companion submission", ended_at=time.time())
        raise TtsServerError("TTS submission cancelled", 409)
    submit_deadline = time.monotonic() + timeout
    if deadline is not None:
        submit_deadline = min(submit_deadline, float(deadline))
    try:
        server_job_id = _submit_to_server(
            model,
            body,
            timeout=min(5.0, max(0.05, submit_deadline - time.monotonic())),
            deadline=submit_deadline,
            cancel=cancel,
        )
    except Exception as e:
        shutil.rmtree(deliver_dir, ignore_errors=True)
        _job_set(job["id"], status="error", error=str(e), ended_at=time.time())
        log.warning("tts: submit failed (%s): %s", job["id"], e)
        # Surface immediately by re-raising â€” the route can map this to
        # the right HTTP status. The local job dict is still queryable
        # for debugging.
        raise

    with _jobs_lock:
        cancel_pending = bool(
            (_job_cancel_events.get(job["id"]) or threading.Event()).is_set()
            or (_jobs.get(job["id"]) or {}).get("status") == "cancel_requested"
        )
    _job_set(
        job["id"],
        server_job_id=server_job_id,
        status="cancel_requested" if cancel_pending else "running",
        phase="cancelling" if cancel_pending else "submitted",
    )
    try:
        future = _WATCH_EXECUTOR.submit(
            _watch_job,
            job["id"],
            server_job_id,
            model,
            deliver_dir,
            timeout,
            owner=f"tts-companion:{job['id']}",
        )
    except AdmissionRejected as exc:
        cancellation_confirmed = False
        try:
            response = _request_json(
                "POST",
                f"/api/tts/{urllib.parse.quote(model)}/cancel",
                json_body={"job_id": server_job_id},
                timeout=0.75,
            )
            state = str(
                (response or {}).get("status") if isinstance(response, dict) else ""
            ).strip().lower()
            cancellation_confirmed = state in ("cancelled", "canceled")
        except Exception:
            pass
        if cancellation_confirmed:
            shutil.rmtree(deliver_dir, ignore_errors=True)
            _job_set(
                job["id"],
                status="error",
                phase="admission-failed-stopped",
                error=str(exc),
                ended_at=time.time(),
            )
        else:
            _job_set(
                job["id"],
                status="cancel_requested",
                phase="admission-cancel-pending",
                error="watcher admission failed and upstream cancellation is unconfirmed",
            )
        raise RuntimeError(str(exc)) from exc
    with _jobs_lock:
        _job_futures[job["id"]] = future

    def release(_future) -> None:
        with _jobs_lock:
            _job_futures.pop(job["id"], None)

    future.add_done_callback(release)
    if cancel_pending:
        cancel_job(job["id"])
    return get_job(job["id"]) or job


def cancel_job(job_id: str) -> dict | None:
    """Request cancellation and terminalize only after owned work confirms it."""
    with _jobs_lock:
        j = _jobs.get(job_id)
        if not j:
            return None
        if j["status"] in ("done", "cancelled", "error"):
            return copy.deepcopy(j)
        srv = j.get("server_job_id")
        model = j.get("model")
        future = _job_futures.get(job_id)
        event = _job_cancel_events.get(job_id)
        j["status"] = "cancel_requested"
        j["state"] = "cancel-requested"
        j["terminal"] = False
        j["phase"] = "cancelling"
        j["cancel_requested_at"] = j.get("cancel_requested_at") or time.time()
    if event is not None:
        event.set()
    # Once an upstream ID exists the watcher is the confirmation channel and
    # must stay alive even if it has not started executing yet.
    watcher_cancelled = bool(not srv and future is not None and future.cancel())
    if not srv:
        if watcher_cancelled:
            _job_set(
                job_id,
                status="cancelled",
                phase="cancelled",
                error="cancelled before upstream submission completed",
                ended_at=time.time(),
            )
            return get_job(job_id)
    if srv and model:
        try:
            response = _request_json(
                "POST",
                f"/api/tts/{urllib.parse.quote(model)}/cancel",
                json_body={"job_id": srv},
                timeout=min(5.0, HTTP_TIMEOUT_SECS),
            )
            upstream_state = str(
                (response or {}).get("status") if isinstance(response, dict) else ""
            ).strip().lower()
            if upstream_state in ("cancelled", "canceled"):
                _job_set(
                    job_id,
                    status="cancelled",
                    phase="cancelled",
                    message="upstream confirmed cancellation",
                    ended_at=time.time(),
                )
        except Exception as e:
            log.warning("tts: server-side cancel failed (%s): %s", srv, e)
            _job_set(
                job_id,
                status="cancel_requested",
                phase="cancel_pending",
                error="upstream cancellation is pending confirmation",
            )
    return get_job(job_id)


def shutdown_jobs() -> dict:
    """Boundedly cancel companion work, then release every watcher."""
    _WATCH_EXECUTOR.close_admission()
    with _jobs_lock:
        active_ids = [
            str(job.get("id") or "")
            for job in _jobs.values()
            if job.get("status") not in _TTS_TERMINAL
        ]
        futures = dict(_job_futures)
        cancel_rows = [
            (str(job.get("id") or ""), job.get("server_job_id"), job.get("model"))
            for job in _jobs.values()
            if str(job.get("id") or "") in active_ids
            if job.get("server_job_id") and job.get("model")
        ]
        for job_id in active_ids:
            job = _jobs.get(job_id)
            if not job:
                continue
            event = _job_cancel_events.get(job_id)
            if event is not None:
                event.set()
            job["status"] = "cancel_requested"
            job["state"] = "cancel-requested"
            job["terminal"] = False
            job["phase"] = "shutdown-cancelling"
    confirmed_ids: set[str] = set()
    for job_id, server_job_id, model in cancel_rows:
        try:
            response = _request_json(
                "POST",
                f"/api/tts/{urllib.parse.quote(str(model))}/cancel",
                json_body={"job_id": server_job_id},
                timeout=0.75,
            )
            state = str((response or {}).get("status") if isinstance(response, dict) else "").lower()
            if state in ("cancelled", "canceled"):
                confirmed_ids.add(job_id)
                _job_set(
                    job_id,
                    status="cancelled",
                    phase="shutdown",
                    error="application shutdown",
                    ended_at=time.time(),
                )
        except Exception:
            pass
    queued = 0
    for job_id, future in futures.items():
        if future.cancel():
            queued += 1
            confirmed_ids.add(job_id)
            _job_set(
                job_id,
                status="cancelled",
                phase="shutdown",
                error="application shutdown",
                ended_at=time.time(),
            )
    deadline = time.monotonic() + 2.5
    for future in futures.values():
        if future.done():
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        with contextlib.suppress(Exception):
            future.result(timeout=remaining)
    _WATCH_EXECUTOR.shutdown(wait=False, cancel_futures=True)
    with _jobs_lock:
        completed = sum(
            1 for job_id in active_ids
            if (_jobs.get(job_id) or {}).get("status") in _TTS_TERMINAL
        )
    return {
        "cancel_requested": len(active_ids),
        "cancelled": completed,
        "queued_cancelled": queued,
        "upstream_confirmed": len(confirmed_ids),
        "unfinished": max(0, len(active_ids) - completed),
    }


def job_metrics() -> dict:
    with _jobs_lock:
        _reap_jobs_locked()
        active = sum(1 for job in _jobs.values() if job.get("status") not in _TTS_TERMINAL)
        reserved_bytes = sum(
            reservation.size for reservation in _job_storage_reservations.values()
        )
        return {
            "retained": len(_jobs),
            "active": active,
            "futures": len(_job_futures),
            "storage_reservations": len(_job_storage_reservations),
            "storage_reserved_bytes": reserved_bytes,
            "history_limit": MAX_RETAINED_TTS_JOBS,
            "history_ttl_seconds": JOB_TTL_SECONDS,
            "executor": _WATCH_EXECUTOR.metrics(),
        }


# â”€â”€ Dry-run + sync convenience â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
def dryrun(model: str, *, text: str, params: dict | None = None) -> Any:
    """Pre-flight: returns the chunk plan + estimated runtime + save_path
    resolution without spawning a worker. Cheap; safe to call on every
    text edit if the frontend wants live ETA updates."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text required")
    if len(text.strip()) > TTS_MAX_TEXT_CHARS:
        raise ValueError(f"text has {len(text.strip())} characters; limit is {TTS_MAX_TEXT_CHARS}")
    body: dict[str, Any] = {"text": text}
    if isinstance(params, dict):
        for k, v in params.items():
            if k in ("deliver_to", "save_path", "text"):
                continue
            if v is None:
                continue
            body[k] = v
    return _request_json(
        "POST", f"/api/tts/{urllib.parse.quote(model)}/dryrun",
        json_body=body, timeout=HTTP_TIMEOUT_SECS)


def generate_sync(
    *,
    model: str,
    text: str,
    params: dict | None = None,
    generate_srt: bool = False,
    srt_words_per_line: int = 3,
    srt_size: str = "base",
    poll_interval: float = POLL_INTERVAL_SECS,
    timeout: float = MAX_GENERATE_WAIT_SECS,
) -> dict:
    """Blocking convenience wrapper around :func:`generate_async`. Useful
    for tests, CLI tools, and the unit-test smoke runs. Production HTTP
    routes should prefer the async version so the route handler returns
    quickly."""
    job = generate_async(model=model, text=text, params=params,
                        generate_srt=generate_srt,
                        srt_words_per_line=srt_words_per_line,
                        srt_size=srt_size,
                        timeout=timeout)
    deadline = time.time() + timeout
    while True:
        snap = get_job(job["id"]) or {}
        st = snap.get("status")
        if st in ("done", "error", "cancelled"):
            return snap
        if time.time() > deadline:
            cancel_job(job["id"])
            raise TimeoutError(
                f"TTS generate_sync exceeded {timeout}s (job {job['id']})")
        time.sleep(poll_interval)


__all__ = [
    # Errors
    "TtsServerError", "TtsUnreachable", "TtsAuthError",
    # Diagnostics
    "auth_info", "discovery_info", "server_alive", "setup_status",
    # Catalog / schema
    "list_models", "get_devices", "list_workers", "gpu_placement", "manage_model", "get_schema", "get_capabilities",
    "get_config",
    # Voices
    "list_builtin_voices", "list_voices", "upload_voice",
    "delete_voice", "rename_voice",
    # Install
    "install_model", "uninstall_model",
    # Generate
    "generate_async", "generate_sync", "dryrun",
    "get_job", "list_jobs", "cancel_job",
    # SRT helper
    "parse_srt",
    # Constants the route layer / tests reference
    "OUT_DIR", "DEFAULT_BASE_URL", "DEFAULT_TOKEN_FILE",
    "TTS_MAX_TEXT_CHARS", "TTS_MAX_CONTROL_REQUEST_BYTES",
    "TTS_MAX_CONTROL_RESPONSE_BYTES", "TTS_MAX_AUDIO_BYTES",
    "TTS_MIN_FREE_BYTES", "TTS_JOB_STORAGE_BUDGET_BYTES", "validate_audio_file",
]
