"""Bounded loopback-only client for local media search APIs (e.g. ImageBuddy on 127.0.0.1:5000).

Used by Canvas and VME to browse/search local photos and videos and capture
selected items into AR's immutable ProductArtifactStore so they render cleanly
under AR's strict 'self' Content-Security-Policy.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_MEDIA_BYTES = 24 * 1024 * 1024
_MAX_REDIRECTS = 5
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_INTERNAL_STATIC_PORTS = frozenset({10190, 18190})
_INTERNAL_WORKER_PORT_RANGE = (19100, 19999)
_NAT64_NETWORKS = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
)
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
    lowered = host.lower().strip("[]")
    if lowered in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        ip = ipaddress.ip_address(lowered)
        if ip.is_loopback:
            return True
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            return ip.ipv4_mapped.is_loopback
        return False
    except ValueError:
        return False


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if any(ip in net for net in _NAT64_NETWORKS):
            return False
        if ip.ipv4_mapped is not None:
            return _is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and not _is_public_ip(ip.sixtofour):
            return False
        if ip.teredo is not None and not all(_is_public_ip(addr) for addr in ip.teredo):
            return False
    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def _forbidden_loopback_ports() -> set[int]:
    ports = set(_INTERNAL_STATIC_PORTS)
    for var in ("AR_PORT", "AR_TTS_PORT", "AR_OMNI_PORT", "AR_COMFY_PORT"):
        raw = os.environ.get(var, "").strip()
        if raw.isdigit():
            val = int(raw)
            if 1 <= val <= 65535:
                ports.add(val)
    return ports


def _reject_control_port(parsed) -> None:
    if not parsed.hostname:
        return
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Media URL has an invalid port") from exc
    if _is_loopback_host(parsed.hostname) and port is not None:
        lo, hi = _INTERNAL_WORKER_PORT_RANGE
        if port in _forbidden_loopback_ports() or lo <= port <= hi:
            raise ValueError("Local media API cannot target Agent Rocko control or internal worker ports")


def _validate_and_resolve_url(url: str) -> tuple[object, bool, tuple[str, ...]]:
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise ValueError("Media URL must use http:// or https://")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Media URL cannot include embedded credentials")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("Media URL has an invalid port") from exc
    if not 1 <= port <= 65535:
        raise ValueError("Media URL port out of range")
    _reject_control_port(parsed)

    host = parsed.hostname
    if _is_loopback_host(host):
        return parsed, True, ()

    # Non-loopback URLs must resolve exclusively to strictly public IPs.
    stripped_host = host.strip("[]")
    try:
        literal_ip = ipaddress.ip_address(stripped_host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if not _is_public_ip(literal_ip):
            raise ValueError("Media URL target IP is not a public address")
        return parsed, False, (str(literal_ip),)

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise RuntimeError(f"Could not resolve media host {host!r}: {exc}") from exc
    if not infos:
        raise ValueError(f"Media host {host!r} resolved to no addresses")

    resolved: list[str] = []
    for _family, _socktype, _proto, _canon, sockaddr in infos:
        addr_text = sockaddr[0]
        try:
            ip = ipaddress.ip_address(addr_text.split("%", 1)[0])
        except ValueError as exc:
            raise ValueError("Media URL resolved to an invalid IP address") from exc
        if not _is_public_ip(ip):
            raise ValueError("Media URL resolved to a non-public IP address")
        if addr_text not in resolved:
            resolved.append(addr_text)
    return parsed, False, tuple(resolved)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _PinnedHttpConnection(http.client.HTTPConnection):
    def __init__(self, host, port=None, *, addresses: tuple[str, ...] = (), **kwargs):
        super().__init__(host, port=port, **kwargs)
        self._pinned_addresses = addresses

    def connect(self):
        if not self._pinned_addresses:
            return super().connect()
        last_error: OSError | None = None
        for addr in self._pinned_addresses:
            try:
                self.sock = socket.create_connection((addr, self.port), self.timeout, self.source_address)
                return
            except OSError as exc:
                last_error = exc
        raise last_error or OSError("Unable to connect to validated media address")


class _PinnedHttpsConnection(http.client.HTTPSConnection):
    def __init__(self, host, port=None, *, addresses: tuple[str, ...] = (), **kwargs):
        super().__init__(host, port=port, **kwargs)
        self._pinned_addresses = addresses

    def connect(self):
        if not self._pinned_addresses:
            return super().connect()
        last_error: OSError | None = None
        for addr in self._pinned_addresses:
            raw_sock = None
            try:
                raw_sock = socket.create_connection((addr, self.port), self.timeout, self.source_address)
                self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
                return
            except OSError as exc:
                last_error = exc
                if raw_sock is not None:
                    try:
                        raw_sock.close()
                    except OSError:
                        pass
        raise last_error or OSError("Unable to connect to validated media address")


class _PinnedHttpHandler(urllib.request.HTTPHandler):
    def __init__(self, addresses: tuple[str, ...]):
        super().__init__()
        self._addresses = addresses

    def http_open(self, req):
        return self.do_open(
            lambda host, **kw: _PinnedHttpConnection(host, addresses=self._addresses, **kw),
            req,
        )


class _PinnedHttpsHandler(urllib.request.HTTPSHandler):
    def __init__(self, addresses: tuple[str, ...]):
        super().__init__(context=ssl.create_default_context())
        self._addresses = addresses

    def https_open(self, req):
        return self.do_open(
            lambda host, **kw: _PinnedHttpsConnection(host, addresses=self._addresses, **kw),
            req,
        )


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


def _curl_single_hop(
    url: str,
    *,
    method: str,
    token: str,
    body: bytes | None,
    max_bytes: int,
    remaining_timeout: float,
) -> tuple[int, bytes, str, str]:
    """Execute one non-redirecting curl.exe hop with a strict streaming stdout cap."""
    meta_marker = b"\n__AR_META__"
    meta_overhead = 4096
    max_stream_bytes = max_bytes + meta_overhead
    timeout_sec = max(1, int(remaining_timeout))
    cmd = [
        "/mnt/c/Windows/System32/curl.exe",
        "-sS",
        "--max-time",
        str(timeout_sec),
        "--max-filesize",
        str(max_bytes),
        "-X",
        method,
        "-w",
        "\n__AR_META__%{http_code}|%{redirect_url}|%{content_type}",
    ]
    if token:
        cmd.extend(["-H", f"Authorization: Bearer {token}"])
    if body is not None:
        cmd.extend(["-H", "Content-Type: application/json", "--data-binary", "@-"])
    cmd.append(url)

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if body is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_wsl_interop_env(),
    )
    stderr_chunks: list[bytes] = []

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        total = 0
        try:
            while total < 8192:
                chunk = proc.stderr.read(min(2048, 8192 - total))
                if not chunk:
                    break
                stderr_chunks.append(chunk)
                total += len(chunk)
        finally:
            try:
                proc.stderr.close()
            except OSError:
                pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()
    deadline = time.monotonic() + remaining_timeout + 5.0
    buf = bytearray()
    try:
        if body is not None and proc.stdin is not None:
            try:
                proc.stdin.write(body)
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        assert proc.stdout is not None
        while True:
            if time.monotonic() > deadline:
                proc.kill()
                proc.wait(timeout=5)
                raise TimeoutError("Local media request timed out")
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_stream_bytes:
                proc.kill()
                proc.wait(timeout=5)
                raise ValueError("Media item exceeds size limit")
        wait_left = max(0.5, deadline - time.monotonic())
        proc.wait(timeout=wait_left)
    except Exception:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        raise
    finally:
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass
        err_thread.join(timeout=1.0)

    if proc.returncode != 0:
        err = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()[:200]
        raise RuntimeError(f"Local media request failed: {err or f'exit {proc.returncode}'}")
    idx = buf.rfind(meta_marker)
    if idx < 0:
        raise RuntimeError("Local media response lacked status metadata")
    raw = bytes(buf[:idx])
    meta_str = bytes(buf[idx + len(meta_marker):]).decode("ascii", errors="replace").strip()
    parts = meta_str.split("|", 2)
    status = int(parts[0]) if parts and parts[0].isdigit() else 500
    redirect_url = parts[1].strip() if len(parts) > 1 else ""
    ctype = parts[2].split(";")[0].strip().lower() if len(parts) > 2 else ""
    if len(raw) > max_bytes:
        raise ValueError("Media item exceeds size limit")
    return status, raw, ctype, redirect_url


def _http_call(url: str, *, method: str = "GET", token: str = "", body: bytes | None = None, max_bytes: int = MAX_JSON_BYTES, timeout: int = 20) -> tuple[bytes, str]:
    """Fetch bytes from a validated loopback or public media URL with strict redirect & byte caps."""
    current_url = url
    current_method = method
    current_body = body
    current_token = token
    deadline = time.monotonic() + float(timeout)
    origin: tuple[str, str, int | None] | None = None

    for _hop in range(_MAX_REDIRECTS + 1):
        parsed, is_loopback, pinned_addresses = _validate_and_resolve_url(current_url)
        current_origin = (parsed.scheme.lower(), (parsed.hostname or "").lower(), parsed.port)
        if origin is None:
            origin = current_origin
        elif current_origin != origin or not is_loopback:
            current_token = ""

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Media request timed out")

        use_win_curl = (
            os.name == "posix"
            and is_loopback
            and Path("/mnt/c/Windows/System32/curl.exe").is_file()
        )
        if use_win_curl:
            status, raw, ctype, redirect_url = _curl_single_hop(
                current_url,
                method=current_method,
                token=current_token if is_loopback else "",
                body=current_body,
                max_bytes=max_bytes,
                remaining_timeout=remaining,
            )
            if status in {301, 302, 303, 307, 308} and redirect_url:
                current_url = urljoin(current_url, redirect_url)
                if status in {301, 302, 303} and current_method != "GET":
                    current_method = "GET"
                    current_body = None
                continue
            if status >= 400:
                raise RuntimeError(f"Local media server returned HTTP {status}")
            return raw, ctype

        headers = {"User-Agent": "AgentRocko/1.0"}
        if current_token and is_loopback:
            headers["Authorization"] = f"Bearer {current_token}"
        if current_body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(current_url, data=current_body, headers=headers, method=current_method)
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirectHandler(),
            _PinnedHttpHandler(pinned_addresses),
            _PinnedHttpsHandler(pinned_addresses),
        )
        try:
            with opener.open(req, timeout=remaining) as resp:
                buf = bytearray()
                while True:
                    if time.monotonic() > deadline:
                        raise TimeoutError("Media request timed out")
                    chunk = resp.read(min(65536, max_bytes + 1 - len(buf)))
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        raise ValueError("Media item exceeds size limit")
                if resp.length:
                    raise RuntimeError("Media response ended before its declared Content-Length")
                ctype = str(resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                return bytes(buf), ctype
        except urllib.error.HTTPError as exc:
            if exc.code in {301, 302, 303, 307, 308}:
                location = exc.headers.get("Location") if exc.headers else None
                try:
                    exc.close()
                except Exception:
                    pass
                if not location:
                    raise RuntimeError(f"Media redirect HTTP {exc.code} lacked Location header") from exc
                current_url = urljoin(current_url, location)
                if exc.code in {301, 302, 303} and current_method != "GET":
                    current_method = "GET"
                    current_body = None
                continue
            raise

    raise ValueError("Media URL exceeded maximum redirect hops")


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
