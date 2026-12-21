"""Bounded first-party media HTTP with streaming inputs and no POST replay."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import time
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit
import uuid

from .hosted_media_contracts import MAX_INPUT_BYTES, PROVIDER_ROOTS
from .model_hub_download_worker import _PublicHttpsHandler, validate_download_url

MAX_JSON_BYTES = 128 * 1024 * 1024
CHUNK_BYTES = 256 * 1024
_PATH = re.compile(r"/(?:images/(?:generations|edits)|videos/(?:generations|edits|extensions|[A-Za-z0-9_-]{1,240})|files(?:/[A-Za-z0-9_-]{1,240})?)\Z")


class HostedMediaHTTPError(RuntimeError):
    def __init__(self, status, *, retryable=False):
        super().__init__(f"Media provider returned HTTP {status}")
        self.status = status
        self.retryable = retryable


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check_active(deadline, cancelled):
    if cancelled():
        raise InterruptedError("Hosted media operation cancelled")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Hosted media deadline exceeded")
    return remaining


def _opener():
    # Reuse the qualified public-address pinning/fallback. Never forward an
    # API key through a proxy or redirect, including a different provider host.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(), _PublicHttpsHandler())


def _read(response, maximum, deadline, cancelled):
    length = response.headers.get("Content-Length")
    if length is not None:
        try:
            declared = int(length)
        except ValueError as exc:
            raise ValueError("Media response length is invalid") from exc
        if declared < 0 or declared > maximum:
            raise ValueError("Media response exceeds its byte bound")
    result = bytearray()
    while True:
        check_active(deadline, cancelled)
        block = response.read(min(CHUNK_BYTES, maximum - len(result) + 1))
        if not block:
            return bytes(result)
        result.extend(block)
        if len(result) > maximum:
            raise ValueError("Media response exceeds its byte bound")


def _request(provider, method, path, key, *, body, content_type, length, deadline, cancelled):
    if provider not in PROVIDER_ROOTS or not isinstance(path, str) or _PATH.fullmatch(path) is None:
        raise ValueError("Unsupported first-party media endpoint")
    if method not in {"GET", "POST", "DELETE"}:
        raise ValueError("Unsupported media HTTP method")
    if not isinstance(key, str) or not key or any(c in key for c in "\r\n\x00"):
        raise ValueError("A valid provider API key is required")
    remaining = check_active(deadline, cancelled)
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "AgentRocko/1"}
    if body is not None:
        headers.update({"Content-Type": content_type, "Content-Length": str(length)})
    request = urllib.request.Request(PROVIDER_ROOTS[provider] + path, headers=headers, data=body, method=method)
    try:
        with _opener().open(request, timeout=min(180.0, remaining)) as response:
            raw = _read(response, MAX_JSON_BYTES, deadline, cancelled)
    except urllib.error.HTTPError as error:
        status = int(error.code)
        error.close()
        # Never include a provider body, URL, bearer token, or submitted prompt
        # in a durable failure string. Only GET failures are eligible for retry.
        raise HostedMediaHTTPError(status, retryable=method == "GET" and (status in {408, 429} or status >= 500)) from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, (InterruptedError, TimeoutError)):
            raise error.reason from None
        raise OSError("Media provider could not be reached; submission outcome may be unknown") from None
    check_active(deadline, cancelled)
    if method == "DELETE" and not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Media provider returned invalid JSON") from None
    if not isinstance(value, dict):
        raise ValueError("Media provider response must be an object")
    return value


def request_json(provider, method, path, key, *, payload=None, deadline, cancelled):
    body = None if payload is None else json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
    if body is not None and len(body) > 128 * 1024:
        raise ValueError("Media request metadata exceeds its bound")
    return _request(provider, method, path, key, body=body, content_type="application/json",
                    length=0 if body is None else len(body), deadline=deadline, cancelled=cancelled)


def request_multipart(provider, path, key, *, fields, files, deadline, cancelled):
    """Stream owned input files; do not join a 256 MiB multipart body in RAM."""
    boundary = "ar-media-" + uuid.uuid4().hex
    parts, length, total = [], 0, 0
    if len(fields) > 32 or len(files) > 16:
        raise ValueError("Multipart input count exceeds its bound")
    for name, value in fields:
        if not re.fullmatch(r"[A-Za-z0-9_\[\]]{1,64}", name):
            raise ValueError("Invalid multipart field")
        encoded = str(value).encode()
        if len(encoded) > 32768:
            raise ValueError("Multipart metadata exceeds its bound")
        part = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode() + encoded + b"\r\n"
        parts.append(part)
        length += len(part)
    for name, source, media_type in files:
        if not re.fullmatch(r"[A-Za-z0-9_\[\]]{1,64}", name) or not re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", media_type):
            raise ValueError("Invalid multipart file field")
        source = Path(source)
        metadata = source.lstat()
        if not stat.S_ISREG(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
            raise ValueError("Media input must be an owned regular file")
        total += metadata.st_size
        if metadata.st_size < 1 or total > MAX_INPUT_BYTES:
            raise ValueError("Media input exceeds its combined byte bound")
        extension = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "video/mp4": ".mp4"}.get(media_type)
        if extension is None:
            raise ValueError("Unsupported media upload type")
        header = (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="input{extension}"\r\n'
                  f'Content-Type: {media_type}\r\n\r\n').encode()
        parts.extend([header, (source, metadata), b"\r\n"])
        length += len(header) + metadata.st_size + 2
    ending = f"--{boundary}--\r\n".encode()
    parts.append(ending)
    length += len(ending)

    def chunks():
        for part in parts:
            check_active(deadline, cancelled)
            if isinstance(part, bytes):
                yield part
                continue
            source, before = part
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(source, flags), "rb") as stream:
                opened = os.fstat(stream.fileno())
                def identity(m):
                    return m.st_dev, m.st_ino, m.st_size, m.st_mtime_ns
                if not stat.S_ISREG(opened.st_mode) or identity(opened) != identity(before):
                    raise ValueError("Media input changed before upload")
                remaining = before.st_size
                while remaining:
                    check_active(deadline, cancelled)
                    block = stream.read(min(CHUNK_BYTES, remaining))
                    if not block:
                        raise ValueError("Media input shrank during upload")
                    remaining -= len(block)
                    yield block
                if stream.read(1) or identity(os.fstat(stream.fileno())) != identity(opened):
                    raise ValueError("Media input changed during upload")
    return _request(provider, "POST", path, key, body=chunks(),
                    content_type=f"multipart/form-data; boundary={boundary}", length=length,
                    deadline=deadline, cancelled=cancelled)


def download_xai_asset(url, destination, *, maximum, deadline, cancelled):
    """No credential header. Revalidate every signed asset redirect."""
    current = url
    destination = Path(destination)
    for _ in range(5):
        validate_download_url(current)
        host = urlsplit(current).hostname
        if host != "x.ai" and not host.endswith(".x.ai"):
            raise ValueError("Generated asset is outside the xAI HTTPS domain")
        timeout = min(60.0, check_active(deadline, cancelled))
        try:
            response = _opener().open(urllib.request.Request(current, headers={"User-Agent": "AgentRocko/1"}), timeout=timeout)
        except urllib.error.HTTPError as error:
            status, location = error.code, error.headers.get("Location")
            error.close()
            if 300 <= status < 400 and location:
                current = urljoin(current, location)
                continue
            raise HostedMediaHTTPError(status) from None
        with response, destination.open("xb") as output:
            observed = 0
            while True:
                check_active(deadline, cancelled)
                block = response.read(min(CHUNK_BYTES, maximum - observed + 1))
                if not block:
                    if not observed:
                        raise ValueError("Generated asset is empty")
                    return observed
                observed += len(block)
                if observed > maximum:
                    raise ValueError("Generated asset exceeds its byte bound")
                output.write(block)
    raise ValueError("Generated asset exceeded its redirect bound")
