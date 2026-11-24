"""Strict stdlib transport for xAI API JSON and temporary x.ai assets."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Iterable

import bridge_llm_providers


API_ROOT = "https://api.x.ai/v1"
MAX_JSON_BYTES = 128 * 1024 * 1024
MAX_FILE_BYTES = 50_000_000


class AiMediaError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable = bool(retryable)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_limited(response: Any, limit: int) -> bytes:
    data = response.read(limit + 1)
    if len(data) > limit:
        raise AiMediaError(f"response exceeded {limit} bytes")
    return data


def _api_headers(key: str) -> dict[str, str]:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
        "User-Agent": "VideoMakerEditor/0.1",
    }


def request_json(method: str, path: str, key: str, *, body: dict[str, Any] | None = None,
                 timeout: float = 60.0) -> dict[str, Any]:
    if not path.startswith("/") or ".." in path or "?" in path or "#" in path:
        raise AiMediaError("invalid xAI API path")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(API_ROOT + path, headers=_api_headers(key), data=data, method=method)
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=max(1.0, min(float(timeout), 120.0))) as response:
            status = int(getattr(response, "status", None) or response.getcode())
            if status >= 300:
                raise AiMediaError(f"xAI API returned HTTP {status}")
            raw = _read_limited(response, MAX_JSON_BYTES)
    except urllib.error.HTTPError as exc:
        body_text = ""
        try:
            body_text = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:
            pass
        safe = body_text.replace(key, "***") if key else body_text
        status = int(exc.code)
        raise AiMediaError(
            f"xAI API HTTP {status}: {safe or exc.reason}",
            retryable=status in {408, 425, 429} or status >= 500,
            status=status,
        ) from exc
    except urllib.error.URLError as exc:
        raise AiMediaError(f"xAI API network error: {exc.reason}", retryable=True) from exc
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise AiMediaError("xAI API response was not JSON", retryable=method == "GET") from exc
    if not isinstance(parsed, dict):
        raise AiMediaError("xAI API response was not an object", retryable=method == "GET")
    return parsed


def _quoted(value: str) -> str:
    return str(value).replace("\\", "_").replace('"', "_").replace("\r", "_").replace("\n", "_")


def request_multipart(
    path: str,
    key: str,
    *,
    fields: Iterable[tuple[str, Any]],
    files: Iterable[tuple[str, Path, str]],
    timeout: float = 120.0,
) -> dict[str, Any]:
    if not path.startswith("/") or ".." in path or "?" in path or "#" in path:
        raise AiMediaError("invalid xAI API path")
    boundary = "----vme-xai-" + uuid.uuid4().hex
    marker = ("--" + boundary).encode("ascii")
    parts: list[bytes] = []
    # Keep caller order: xAI requires expires_after to precede the file part.
    for name, value in fields:
        if value is None:
            continue
        parts.extend([
            marker,
            f'Content-Disposition: form-data; name="{_quoted(name)}"'.encode("utf-8"),
            b"",
            str(value).encode("utf-8"),
        ])
    for name, source, content_type in files:
        path_obj = Path(source)
        size = path_obj.stat().st_size
        if size < 1 or size > MAX_FILE_BYTES:
            raise AiMediaError("xAI input file is empty or exceeds the 50 MB Files API limit")
        parts.extend([
            marker,
            (
                f'Content-Disposition: form-data; name="{_quoted(name)}"; '
                f'filename="{_quoted(path_obj.name)}"'
            ).encode("utf-8"),
            f"Content-Type: {content_type or 'application/octet-stream'}".encode("ascii"),
            b"",
            path_obj.read_bytes(),
        ])
    parts.extend([("--" + boundary + "--").encode("ascii"), b""])
    raw_body = b"\r\n".join(parts)
    if len(raw_body) > MAX_FILE_BYTES + (1024 * 1024):
        raise AiMediaError("xAI multipart request exceeds the Files API limit")
    headers = {
        "Accept": "application/json",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Authorization": f"Bearer {key}",
        "User-Agent": "VideoMakerEditor/0.1",
    }
    request = urllib.request.Request(API_ROOT + path, headers=headers, data=raw_body, method="POST")
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=max(1.0, min(float(timeout), 180.0))) as response:
            raw = _read_limited(response, MAX_JSON_BYTES)
    except urllib.error.HTTPError as exc:
        text = ""
        try:
            text = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:
            pass
        if key:
            text = text.replace(key, "***")
        status = int(exc.code)
        raise AiMediaError(
            f"xAI API HTTP {status}: {text or exc.reason}",
            retryable=status in {408, 425, 429} or status >= 500,
            status=status,
        ) from exc
    except urllib.error.URLError as exc:
        raise AiMediaError(f"xAI API network error: {exc.reason}", retryable=True) from exc
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise AiMediaError("xAI API response was not JSON") from exc
    if not isinstance(parsed, dict):
        raise AiMediaError("xAI API response was not an object")
    return parsed


def upload_file(path: Path, key: str, *, content_type: str, expires_after: int = 3600,
                timeout: float = 120.0) -> dict[str, Any]:
    ttl = max(3600, min(2_592_000, int(expires_after)))
    return request_multipart(
        "/files", key,
        fields=[("expires_after", ttl), ("purpose", "assistants")],
        files=[("file", Path(path), content_type)], timeout=timeout,
    )


def delete_file(file_id: str, key: str, *, timeout: float = 30.0) -> dict[str, Any]:
    if not file_id or not all(ch.isalnum() or ch in "-_" for ch in file_id):
        raise AiMediaError("invalid xAI file id")
    return request_json("DELETE", f"/files/{file_id}", key, timeout=timeout)


def xai_asset_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:
        raise AiMediaError("generated asset URL was malformed") from exc
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not host or not (host == "x.ai" or host.endswith(".x.ai")):
        raise AiMediaError("generated asset URL was outside the x.ai HTTPS domain")
    ok, reason = bridge_llm_providers.validate_remote_url(url, allow_local=False)
    if not ok:
        raise AiMediaError(f"generated asset URL rejected: {reason}")
    return urllib.parse.urlunsplit(parsed._replace(fragment=""))


def download_asset(url: str, destination: Path, *, max_bytes: int, cancel_event: Any) -> int:
    current = xai_asset_url(url)
    opener = urllib.request.build_opener(_NoRedirect())
    for _redirect in range(5):
        request = urllib.request.Request(current, headers={"User-Agent": "VideoMakerEditor/0.1"}, method="GET")
        try:
            response = opener.open(request, timeout=60.0)
        except urllib.error.HTTPError as exc:
            if 300 <= int(exc.code) < 400 and exc.headers.get("Location"):
                current = xai_asset_url(urllib.parse.urljoin(current, exc.headers["Location"]))
                continue
            raise AiMediaError(f"generated asset download HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise AiMediaError(
                f"generated asset download network error: {exc.reason}", retryable=True,
            ) from exc
        with response:
            length = response.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > max_bytes:
                        raise AiMediaError("generated asset exceeds the download size limit")
                except ValueError:
                    pass
            destination.parent.mkdir(parents=True, exist_ok=True)
            received = 0
            with destination.open("wb") as handle:
                while True:
                    if cancel_event.is_set():
                        raise InterruptedError("AI media generation cancelled")
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > max_bytes:
                        raise AiMediaError("generated asset exceeds the download size limit")
                    handle.write(chunk)
            return received
    raise AiMediaError("generated asset redirected too many times")
