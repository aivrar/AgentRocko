"""Bounded loopback-only client for local media search APIs (e.g. ImageBuddy on 127.0.0.1:5000).

Used by Canvas and VME to browse/search local photos and videos and capture
selected items into AR's immutable ProductArtifactStore so they render cleanly
under AR's strict 'self' Content-Security-Policy.
"""

from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlsplit

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_MEDIA_BYTES = 24 * 1024 * 1024
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_IMAGE_MIMES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
}
_VIDEO_MIMES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".m4v": "video/mp4",
}


def _is_loopback_host(host: str) -> bool:
    lowered = host.lower()
    if lowered in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(lowered).is_loopback
    except ValueError:
        return False


def _reject_control_port(parsed) -> None:
    if parsed.hostname and _is_loopback_host(parsed.hostname) and parsed.port in {10190}:
        raise ValueError("Local media API cannot target Agent Rocko's own control port")


class _SafeMediaRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme.lower() not in _ALLOWED_SCHEMES or not parsed.hostname:
            raise ValueError("Media URL must use http:// or https://")
        _reject_control_port(parsed)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and not _is_loopback_host(parsed.hostname):
            redirected.remove_header("Authorization")
        return redirected


def validate_loopback_base_url(base_url: str) -> str:
    if not isinstance(base_url, str):
        raise ValueError("Local media endpoint must be text")
    cleaned = base_url.strip().rstrip("/")
    if not cleaned or len(cleaned) > 256:
        raise ValueError("Local media endpoint is invalid")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "http" or not parsed.hostname:
        raise ValueError("Local media endpoint must use http:// on loopback")
    if not _is_loopback_host(parsed.hostname):
        raise ValueError("Local media API only permits loopback endpoints (127.0.0.1 / localhost)")
    _reject_control_port(parsed)
    return cleaned


def _wsl_interop_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("PYTHON")
        and not k.upper().startswith("WEBVIEW2_")
        and k not in {"VIRTUAL_ENV", "TEMP", "TMP", "TMPDIR"}
    }
    if os.name == "posix" and Path("/mnt/c/Windows/System32/curl.exe").is_file():
        current = env.get("WSL_INTEROP", "")
        if not (current and _socket_alive(current)):
            wsl_run = Path("/run/WSL")
            if wsl_run.is_dir():
                for candidate in sorted(wsl_run.glob("*_interop"), key=lambda p: p.stat().st_mtime, reverse=True):
                    if _socket_alive(str(candidate)):
                        env["WSL_INTEROP"] = str(candidate)
                        break
    return env


def _socket_alive(path: str) -> bool:
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        try:
            sock.connect(path)
            return True
        finally:
            sock.close()
    except OSError:
        return False


def _http_call(url: str, *, method: str = "GET", token: str = "", body: bytes | None = None, max_bytes: int = MAX_JSON_BYTES, timeout: int = 20) -> tuple[bytes, str]:
    """Fetch bytes from a loopback or public media URL, using Windows curl.exe when inside WSL for Windows loopback."""
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise ValueError("Media URL must use http:// or https://")
    _reject_control_port(parsed)
    use_win_curl = (
        os.name == "posix"
        and _is_loopback_host(parsed.hostname)
        and Path("/mnt/c/Windows/System32/curl.exe").is_file()
    )
    if use_win_curl:
        cmd = [
            "/mnt/c/Windows/System32/curl.exe",
            "-sS",
            "-L",
            "--max-time",
            str(timeout),
            "--max-filesize",
            str(max_bytes),
            "-X",
            method,
            "-w",
            "\n__AR_META__%{http_code} %{content_type}",
        ]
        if token:
            cmd.extend(["-H", f"Authorization: Bearer {token}"])
        if body is not None:
            cmd.extend(["-H", "Content-Type: application/json", "--data-binary", "@-"])
        cmd.append(url)
        proc = subprocess.run(
            cmd,
            input=body,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_wsl_interop_env(),
            timeout=timeout + 5,
            check=False,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()[:200]
            raise RuntimeError(f"Local media request failed: {err or f'exit {proc.returncode}'}")
        marker = b"\n__AR_META__"
        idx = proc.stdout.rfind(marker)
        if idx < 0:
            raise RuntimeError("Local media response lacked status metadata")
        raw = proc.stdout[:idx]
        meta = proc.stdout[idx + len(marker):].decode("ascii", errors="replace").strip().split(" ", 1)
        status = int(meta[0]) if meta and meta[0].isdigit() else 500
        ctype = meta[1].split(";")[0].strip().lower() if len(meta) > 1 else ""
        if status >= 400:
            raise RuntimeError(f"Local media server returned HTTP {status}")
        if len(raw) > max_bytes:
            raise ValueError("Media item exceeds size limit")
        return raw, ctype

    headers = {"User-Agent": "AgentRocko/1.0"}
    if token and _is_loopback_host(parsed.hostname):
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    opener = urllib.request.build_opener(_SafeMediaRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError("Media item exceeds size limit")
        # A bounded HTTPResponse.read can return partial bytes on EOF.
        if resp.length:
            raise RuntimeError("Media response ended before its declared Content-Length")
        ctype = str(resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return raw, ctype


def _normalize_items(base_url: str, raw_items: list[dict]) -> list[dict]:
    out = []
    for idx, item in enumerate(raw_items[:24]):
        if not isinstance(item, dict):
            continue
        urls_obj = item.get("urls") if isinstance(item.get("urls"), dict) else {}
        src_data = item.get("source_data") if isinstance(item.get("source_data"), dict) else {}
        file_url = (
            item.get("file_url")
            or urls_obj.get("regular")
            or src_data.get("largeImageURL")
            or src_data.get("webformatURL")
            or item.get("url")
            or item.get("download_url")
            or ""
        )
        thumb_url = (
            item.get("thumb_url")
            or urls_obj.get("small")
            or urls_obj.get("thumb")
            or src_data.get("previewURL")
            or file_url
        )
        if not file_url:
            continue
        if not str(file_url).startswith(("http://", "https://")):
            file_url = base_url + ("" if str(file_url).startswith("/") else "/") + str(file_url)
        if thumb_url and not str(thumb_url).startswith(("http://", "https://")):
            thumb_url = base_url + ("" if str(thumb_url).startswith("/") else "/") + str(thumb_url)
        kind = str(item.get("kind") or "").lower()
        if kind not in {"photo", "video"}:
            kind = "video" if any(str(file_url).lower().endswith(ext) for ext in _VIDEO_MIMES) else "photo"
        title = str(item.get("alt") or item.get("title") or item.get("query") or item.get("filename") or f"Media {idx + 1}")[:120]
        source = str(item.get("source") or item.get("provider") or "local")[:40]
        out.append({
            "id": str(item.get("id") or item.get("source_id") or idx),
            "title": title,
            "kind": kind,
            "source": source,
            "file_url": str(file_url),
            "thumb_url": str(thumb_url or file_url),
        })
    return out


def fetch_local_media_library(base_url: str, *, token: str = "", per_page: int = 16) -> dict:
    base = validate_loopback_base_url(base_url)
    raw, _ = _http_call(f"{base}/api/v1/images?per_page={max(1, min(30, int(per_page)))}", token=token)
    payload = json.loads(raw)
    data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
    raw_items = data.get("items") or data.get("images") or data.get("results") or []
    return {"items": _normalize_items(base, raw_items), "total": data.get("total", len(raw_items))}


def search_local_media(base_url: str, *, token: str = "", query: str, kind: str = "photo", sources: dict | None = None) -> dict:
    base = validate_loopback_base_url(base_url)
    cleaned_query = str(query or "").strip()
    if not cleaned_query or len(cleaned_query) > 200:
        raise ValueError("Search query must be 1..200 characters")
    if kind not in {"photo", "video"}:
        raise ValueError("Media kind must be photo or video")
    normalized_sources = (
        {str(k): int(v) for k, v in sources.items()}
        if sources is not None and hasattr(sources, "items")
        else {"pixabay": 2, "pexels": 2, "unsplash": 2}
    )
    body = json.dumps({
        "query": cleaned_query,
        "kind": kind,
        "sources": normalized_sources,
    }).encode("utf-8")
    raw, _ = _http_call(f"{base}/api/v1/search", method="POST", token=token, body=body, timeout=30)
    payload = json.loads(raw)
    data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
    raw_items = data.get("results") or data.get("items") or []
    return {"query": cleaned_query, "kind": kind, "count": data.get("count", len(raw_items)), "items": _normalize_items(base, raw_items)}


def download_media_bytes(url: str, *, token: str = "") -> tuple[bytes, str]:
    raw, ctype = _http_call(url, token=token, max_bytes=MAX_MEDIA_BYTES, timeout=30)
    if not raw:
        raise ValueError("Downloaded media item is empty")
    if not ctype or ctype == "application/octet-stream":
        path = urlsplit(url).path.lower()
        for ext, mime in {**_IMAGE_MIMES, **_VIDEO_MIMES}.items():
            if path.endswith(ext):
                ctype = mime
                break
        if not ctype or ctype == "application/octet-stream":
            if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                ctype = "image/png"
            elif raw.startswith(b"\xff\xd8\xff"):
                ctype = "image/jpeg"
            elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
                ctype = "image/webp"
            elif len(raw) > 12 and raw[4:8] == b"ftyp":
                ctype = "video/mp4"
    if not (ctype.startswith("image/") or ctype.startswith("video/") or ctype.startswith("audio/")):
        raise ValueError(f"Unsupported media content type: {ctype or 'unknown'}")
    return raw, ctype
