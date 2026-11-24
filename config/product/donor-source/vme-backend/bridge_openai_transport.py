"""Strict stdlib transport for OpenAI image and Sora media endpoints."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Iterable

import bridge_llm_providers
from bridge_xai_transport import AiMediaError


API_ROOT = "https://api.openai.com/v1"
MAX_JSON_BYTES = 128 * 1024 * 1024
MAX_MULTIPART_BYTES = 256 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _valid_path(path: str) -> str:
    if not path.startswith("/") or ".." in path or "?" in path or "#" in path:
        raise AiMediaError("invalid OpenAI API path")
    return path


def _read_limited(response: Any, limit: int) -> bytes:
    data = response.read(limit + 1)
    if len(data) > limit:
        raise AiMediaError(f"response exceeded {limit} bytes")
    return data


def _error(method: str, key: str, exc: urllib.error.HTTPError) -> AiMediaError:
    body = b""
    try:
        body = exc.read(4097)
    except Exception:
        pass
    text = body[:4096].decode("utf-8", errors="replace")
    if key:
        text = text.replace(key, "***")
    status = int(exc.code)
    return AiMediaError(
        f"OpenAI API HTTP {status}: {text or exc.reason}",
        retryable=status in {408, 425, 429} or status >= 500 or (method == "GET" and status == 409),
        status=status,
    )


def _request(method: str, path: str, key: str, *, data: bytes | None,
             content_type: str | None, timeout: float) -> dict[str, Any]:
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {key}",
        "User-Agent": "VideoMakerEditor/0.1",
    }
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(
        API_ROOT + _valid_path(path), headers=headers, data=data, method=method,
    )
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=max(1.0, min(float(timeout), 180.0))) as response:
            status = int(getattr(response, "status", None) or response.getcode())
            if status >= 300:
                raise AiMediaError(f"OpenAI API returned HTTP {status}")
            raw = _read_limited(response, MAX_JSON_BYTES)
    except urllib.error.HTTPError as exc:
        raise _error(method, key, exc) from exc
    except urllib.error.URLError as exc:
        raise AiMediaError(f"OpenAI API network error: {exc.reason}", retryable=True) from exc
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise AiMediaError("OpenAI API response was not JSON", retryable=method == "GET") from exc
    if not isinstance(parsed, dict):
        raise AiMediaError("OpenAI API response was not an object", retryable=method == "GET")
    return parsed


def request_json(method: str, path: str, key: str, *, body: dict[str, Any] | None = None,
                 timeout: float = 60.0) -> dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    return _request(method, path, key, data=data,
                    content_type="application/json" if body is not None else None,
                    timeout=timeout)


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
    field_rows = list(fields)
    file_rows = [(name, Path(source), content_type) for name, source, content_type in files]
    input_bytes = 0
    for _name, path_obj, _content_type in file_rows:
        size = path_obj.stat().st_size
        if size < 1 or size > MAX_MULTIPART_BYTES:
            raise AiMediaError("OpenAI media input file is empty or exceeds the upload limit")
        input_bytes += size
    if input_bytes > MAX_MULTIPART_BYTES - (1024 * 1024):
        raise AiMediaError("OpenAI media inputs exceed the combined upload limit")
    boundary = "----vme-openai-" + uuid.uuid4().hex
    marker = ("--" + boundary).encode("ascii")
    parts: list[bytes] = []
    for name, value in field_rows:
        if value is None:
            continue
        parts.extend([
            marker,
            f'Content-Disposition: form-data; name="{_quoted(name)}"'.encode("utf-8"),
            b"",
            str(value).encode("utf-8"),
        ])
    for name, path_obj, content_type in file_rows:
        content = path_obj.read_bytes()
        parts.extend([
            marker,
            (
                f'Content-Disposition: form-data; name="{_quoted(name)}"; '
                f'filename="{_quoted(path_obj.name)}"'
            ).encode("utf-8"),
            f"Content-Type: {content_type or 'application/octet-stream'}".encode("ascii"),
            b"",
            content,
        ])
    parts.extend([("--" + boundary + "--").encode("ascii"), b""])
    body = b"\r\n".join(parts)
    if len(body) > MAX_MULTIPART_BYTES:
        raise AiMediaError("OpenAI multipart request exceeds the upload limit")
    return _request(
        "POST", path, key, data=body,
        content_type=f"multipart/form-data; boundary={boundary}", timeout=timeout,
    )


def _safe_redirect_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:
        raise AiMediaError("OpenAI content redirect was malformed") from exc
    host = (parsed.hostname or "").lower().rstrip(".")
    allowed = (
        host == "api.openai.com"
        or host.endswith(".openai.com")
        or host.endswith(".oaistatic.com")
        or host.endswith(".oaiusercontent.com")
    )
    if parsed.scheme != "https" or not allowed:
        raise AiMediaError("OpenAI content redirect left approved HTTPS domains")
    ok, reason = bridge_llm_providers.validate_remote_url(url, allow_local=False)
    if not ok:
        raise AiMediaError(f"OpenAI content redirect rejected: {reason}")
    return urllib.parse.urlunsplit(parsed._replace(fragment=""))


def download_video(video_id: str, destination: Path, key: str, *, max_bytes: int,
                   cancel_event: Any) -> int:
    if not video_id or not all(ch.isalnum() or ch in "-_" for ch in video_id):
        raise AiMediaError("invalid OpenAI video id")
    current = API_ROOT + f"/videos/{video_id}/content"
    opener = urllib.request.build_opener(_NoRedirect())
    for _redirect_index in range(6):
        headers = {"User-Agent": "VideoMakerEditor/0.1"}
        if urllib.parse.urlsplit(current).hostname == "api.openai.com":
            headers["Authorization"] = f"Bearer {key}"
        request = urllib.request.Request(current, headers=headers, method="GET")
        try:
            response = opener.open(request, timeout=120.0)
        except urllib.error.HTTPError as exc:
            if 300 <= int(exc.code) < 400 and exc.headers.get("Location"):
                current = _safe_redirect_url(urllib.parse.urljoin(current, exc.headers["Location"]))
                continue
            raise _error("GET", key, exc) from exc
        except urllib.error.URLError as exc:
            raise AiMediaError(f"OpenAI video download failed: {exc.reason}", retryable=True) from exc
        with response:
            length = response.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > max_bytes:
                        raise AiMediaError("OpenAI video exceeds the download size limit")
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
                        raise AiMediaError("OpenAI video exceeds the download size limit")
                    handle.write(chunk)
            return received
    raise AiMediaError("OpenAI video download redirected too many times")
