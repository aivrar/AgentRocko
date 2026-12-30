"""Bounded resumable Hugging Face file download worker.

This is the Agent Rocko adaptation of TQ's proven ``safe_curl`` and Hub
download-worker path.  The parent owns queueing, cancellation, status, and
shutdown.  This process owns exactly one public HTTPS transfer and publishes
the final file atomically only after size and digest verification.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .disk_space import NotEnoughDiskSpace, require_free
from .hugging_face_access import hugging_face_headers
from .verification_read_cache import release_consumed_read_cache


CHUNK_BYTES = 1024 * 1024
DOWNLOAD_CACHE_WINDOW_BYTES = 64 * 1024 * 1024
MAX_REDIRECTS = 10
SOCKET_TIMEOUT_SECONDS = 60.0
RETRY_DELAYS_SECONDS = (0.0, 2.0, 5.0, 10.0)
USER_AGENT = "AgentRocko/0.1 model-hub"


class DownloadRejected(RuntimeError):
    """The transfer violated an explicit download boundary."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _emit(event: str, **details: object) -> None:
    print(
        json.dumps(
            {"event": event, **details},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        flush=True,
    )


def validate_download_url(url: str) -> str:
    if not isinstance(url, str) or len(url) > 8192 or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        raise DownloadRejected("download URL must be bounded HTTPS text")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.port not in {None, 443} or parsed.fragment):
        raise DownloadRejected("download URL must be public HTTPS")
    return url


_NAT64_NETWORKS = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
)


def _is_strictly_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if any(ip in network for network in _NAT64_NETWORKS):
            return False
        if ip.ipv4_mapped is not None:
            return _is_strictly_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and not _is_strictly_public_ip(ip.sixtofour):
            return False
        if ip.teredo is not None and not all(_is_strictly_public_ip(part) for part in ip.teredo):
            return False
    return (
        ip.is_global
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_unspecified
    )


def _public_https_url(url: str) -> tuple[str, ...]:
    parsed = urlsplit(validate_download_url(url))
    try:
        records = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        raise OSError("download host could not be resolved") from error
    addresses = tuple(dict.fromkeys(record[4][0].split("%", 1)[0] for record in records))
    if not addresses or len(addresses) > 16:
        raise DownloadRejected("download host resolved to no addresses")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not _is_strictly_public_ip(ip):
            raise DownloadRejected("download host resolved to a non-public address")
    # Keep resolver order: it ranks destinations this host can reach first
    # (for example IPv4 before IPv6 on a distro without an IPv6 route).
    return addresses


class _PinnedHttpsConnection(http.client.HTTPSConnection):
    def __init__(self, host, *, public_addresses, **kwargs):
        super().__init__(host, **kwargs)
        self.public_addresses = tuple(public_addresses)

    def connect(self):
        # Try each validated address in turn, as create_connection does for a
        # name, so one unreachable address family is not fatal. TLS failures
        # are not retried on another address.
        last_error = None
        for address in self.public_addresses:
            try:
                raw = socket.create_connection((address, self.port), self.timeout, self.source_address)
            except OSError as error:
                last_error = error
                continue
            try:
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
            except BaseException:
                raw.close()
                raise
            return
        if last_error is None:
            raise OSError("download host has no validated address")
        raise last_error


class _PublicHttpsHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        addresses = _public_https_url(request.full_url)
        return self.do_open(
            lambda host, **kwargs: _PinnedHttpsConnection(host, public_addresses=addresses, **kwargs),
            request, context=self._context,
        )


def _remaining_timeout(deadline: float | None) -> float:
    if deadline is None:
        return SOCKET_TIMEOUT_SECONDS
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise DownloadRejected("download exceeded its time limit")
    return min(SOCKET_TIMEOUT_SECONDS, remaining)


def _open(url: str, *, offset: int, token: str | None = None,
          accept: str = "application/octet-stream",
          deadline: float | None = None) -> tuple[object, str]:
    current = url
    # Avoid DNS rebinding between validation and connection, including redirects.
    # System proxies must not bypass the public-address check.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(), _PublicHttpsHandler())
    for _index in range(MAX_REDIRECTS + 1):
        timeout = _remaining_timeout(deadline)
        validate_download_url(current)
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": accept,
            **hugging_face_headers(current, token),
        }
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        request = urllib.request.Request(current, headers=headers, method="GET")
        try:
            response = opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            if 300 <= error.code < 400:
                try:
                    location = error.headers.get("Location")
                finally:
                    error.close()
                if not location:
                    raise DownloadRejected("redirect omitted its target") from None
                current = urljoin(current, location)
                continue
            raise
        status = int(getattr(response, "status", response.getcode()))
        if 300 <= status < 400:
            location = response.headers.get("Location")
            response.close()
            if not location:
                raise DownloadRejected("redirect omitted its target")
            current = urljoin(current, location)
            continue
        if status not in {200, 206}:
            response.close()
            raise DownloadRejected(f"download returned HTTP {status}")
        return response, current
    raise DownloadRejected("download exceeded its redirect bound")


def _retryable(error: BaseException) -> bool:
    if isinstance(error, urllib.error.HTTPError):
        return error.code in {408, 409, 425, 429, 500, 502, 503, 504}
    return isinstance(error, (OSError, TimeoutError, urllib.error.URLError))


def _hash_prefix(path: Path, *, deadline: float | None = None) -> hashlib._Hash:
    digest = hashlib.sha256()
    if path.exists():
        with path.open("rb") as stream:
            offset = 0
            while chunk := stream.read(CHUNK_BYTES):
                if deadline is not None and time.monotonic() >= deadline:
                    raise DownloadRejected("download exceeded its time limit")
                digest.update(chunk)
                release_consumed_read_cache(stream.fileno(), offset, len(chunk))
                offset += len(chunk)
    return digest


def _download_once(
    url: str,
    destination: Path,
    *,
    maximum_bytes: int,
    expected_size: int | None,
    expected_sha256: str | None,
    token: str | None = None,
    deadline: float | None = None,
) -> tuple[int, str]:
    part = destination.with_name(destination.name + ".part")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not part.exists():
        size = destination.stat().st_size
        if size > maximum_bytes:
            raise DownloadRejected("existing file exceeds the reviewed byte cap")
        if expected_size is not None and size != expected_size:
            raise DownloadRejected("existing file size differs from the reviewed file")
        digest = _hash_prefix(destination, deadline=deadline).hexdigest()
        if expected_sha256 is not None and digest != expected_sha256:
            raise DownloadRejected("existing file digest differs from the reviewed file")
        _emit("complete", bytes_downloaded=size, sha256=digest,
              final_host=urlsplit(url).hostname)
        return size, digest

    offset = part.stat().st_size if part.exists() else 0
    if offset > maximum_bytes or (expected_size is not None and offset > expected_size):
        raise DownloadRejected("partial file exceeds the reviewed size boundary")
    # Without a reviewed digest, bytes saved by an earlier request cannot be
    # authenticated against the current response. Restart these small Hub files.
    if expected_sha256 is None:
        offset = 0
    if expected_size is not None and part.exists() and offset == expected_size and expected_sha256 is not None:
        _emit(
            "progress",
            bytes_downloaded=offset,
            expected_size=expected_size,
            phase="verifying_completed_part",
        )
        observed_sha256 = _hash_prefix(part, deadline=deadline).hexdigest()
        if observed_sha256 == expected_sha256:
            os.replace(part, destination)
            _emit(
                "complete",
                bytes_downloaded=offset,
                sha256=observed_sha256,
                final_host=urlsplit(url).hostname,
            )
            return offset, observed_sha256
        # Stale/corrupt completed partial file; discard and re-download cleanly.
        part.unlink(missing_ok=True)
        offset = 0
    if offset:
        _emit(
            "progress",
            bytes_downloaded=offset,
            expected_size=expected_size,
            phase="verifying_resume_prefix",
        )
    digest = _hash_prefix(part, deadline=deadline) if offset else hashlib.sha256()
    _remaining_timeout(deadline)
    open_kwargs: dict[str, object] = {"offset": offset, "token": token}
    if deadline is not None:
        open_kwargs["deadline"] = deadline
    try:
        response, final_url = _open(url, **open_kwargs)
    except urllib.error.HTTPError as exc:
        if offset > 0 and exc.code == 416:
            offset = 0
            digest = hashlib.sha256()
            _remaining_timeout(deadline)
            open_kwargs["offset"] = 0
            response, final_url = _open(url, **open_kwargs)
        else:
            raise
    status = int(getattr(response, "status", response.getcode()))
    content_range = response.headers.get("Content-Range", "")
    append = offset > 0 and status == 206 and content_range.startswith(f"bytes {offset}-")
    if offset > 0 and not append:
        response.close()
        offset = 0
        digest = hashlib.sha256()
        _remaining_timeout(deadline)
        open_kwargs["offset"] = 0
        response, final_url = _open(url, **open_kwargs)
        status = int(getattr(response, "status", response.getcode()))
    mode = "ab" if append else "wb"
    total = offset if append else 0
    response_length = getattr(response, "length", None)
    last_progress = 0.0
    # Only retire this worker's written partial-file ranges. Dirty pages must
    # reach disk before DONTNEED can release them; never drop the global cache.
    release_writes = hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED")
    cache_start = total
    try:
        with part.open(mode) as stream:
            while True:
                if deadline is not None and time.monotonic() >= deadline:
                    raise DownloadRejected("download exceeded its time limit")
                chunk = response.read(CHUNK_BYTES)
                if not chunk:
                    break
                if total + len(chunk) > maximum_bytes:
                    raise DownloadRejected("download exceeded its byte cap")
                stream.write(chunk)
                digest.update(chunk)
                total += len(chunk)
                if release_writes and total - cache_start >= DOWNLOAD_CACHE_WINDOW_BYTES:
                    stream.flush()
                    getattr(os, "fdatasync", os.fsync)(stream.fileno())
                    release_consumed_read_cache(stream.fileno(), cache_start, total - cache_start)
                    cache_start = total
                now = time.monotonic()
                if now - last_progress >= 1.0:
                    _emit(
                        "progress",
                        bytes_downloaded=total,
                        expected_size=expected_size,
                    )
                    last_progress = now
            stream.flush()
            if release_writes and total > cache_start:
                getattr(os, "fdatasync", os.fsync)(stream.fileno())
                release_consumed_read_cache(stream.fileno(), cache_start, total - cache_start)
    finally:
        response.close()
    received = total - offset
    if response_length is not None and received != response_length:
        raise OSError(
            f"incomplete response: expected {response_length} response bytes, received {received}"
        )
    if expected_size is not None and total != expected_size:
        raise OSError(
            f"incomplete response: expected {expected_size} bytes, received {total}"
        )
    observed_sha256 = digest.hexdigest()
    if expected_sha256 is not None and observed_sha256 != expected_sha256:
        raise DownloadRejected("download digest differs from the reviewed Hugging Face LFS digest")
    os.replace(part, destination)
    _emit(
        "complete",
        bytes_downloaded=total,
        sha256=observed_sha256,
        final_host=urlsplit(final_url).hostname,
    )
    return total, observed_sha256


def _bytes_on_disk(info) -> int:
    """What a file really occupies, from its stat result. A sparse or preallocated partial file has a logical size far
    above its disk blocks, and only the blocks are already paid for. Where blocks are not reported (Windows) the size."""
    blocks = getattr(info, "st_blocks", None)
    return info.st_size if blocks is None else min(blocks * 512, info.st_size)


def download(
    url: str,
    destination: Path,
    *,
    maximum_bytes: int,
    expected_size: int | None,
    expected_sha256: str | None,
    token: str | None = None,
    timeout_seconds: int = 86400,
) -> tuple[int, str]:
    deadline = time.monotonic() + timeout_seconds
    part = destination.with_name(destination.name + ".part")
    if destination.exists() and not part.exists():
        return _download_once(
            url, destination, maximum_bytes=maximum_bytes,
            expected_size=expected_size, expected_sha256=expected_sha256,
            token=token, deadline=deadline,
        )
    # storage1: refuse before any byte is fetched when the disk the file lands on lacks the room for what is left.
    already = _bytes_on_disk(part.stat()) if part.exists() else 0
    require_free(destination.parent, None if expected_size is None else max(expected_size - already, 0),
                 what="This model download")

    from .model_hub_xet import try_xet_download

    verified_digest = None

    def hash_xet_part(path: Path):
        nonlocal verified_digest
        digest = _hash_prefix(path)
        verified_digest = digest.hexdigest()
        return digest

    # Xet errors propagate directly; only an explicit False selects HTTPS.
    if try_xet_download(
        url, destination, maximum_bytes=maximum_bytes,
        expected_size=expected_size, expected_sha256=expected_sha256,
        token=token, hash_prefix=hash_xet_part, emit=_emit,
        rejected=DownloadRejected, deadline=deadline,
    ):
        size = destination.stat().st_size
        if verified_digest is None:
            raise DownloadRejected("Xet verification did not produce a digest")
        _emit("complete", bytes_downloaded=size, sha256=verified_digest,
              final_host=urlsplit(url).hostname)
        return size, verified_digest

    last_error: BaseException | None = None
    for attempt, delay in enumerate(RETRY_DELAYS_SECONDS, start=1):
        _remaining_timeout(deadline)
        if delay:
            remaining = deadline - time.monotonic()
            if remaining <= delay:
                raise DownloadRejected("download exceeded its time limit")
            time.sleep(delay)
        try:
            _emit("attempt", attempt=attempt)
            return _download_once(
                url,
                destination,
                maximum_bytes=maximum_bytes,
                expected_size=expected_size,
                expected_sha256=expected_sha256,
                token=token,
                deadline=deadline,
            )
        except BaseException as error:
            last_error = error
            if time.monotonic() >= deadline and not isinstance(error, DownloadRejected):
                raise DownloadRejected("download exceeded its time limit") from error
            if attempt == len(RETRY_DELAYS_SECONDS) or not _retryable(error):
                raise
            _emit("retry", attempt=attempt, error_type=type(error).__name__)
    raise RuntimeError("download retries ended without a result") from last_error


def main(argv: list[str]) -> int:
    if (
        len(argv) not in {7, 8}
        or argv[1] != "file"
        or (len(argv) == 8 and argv[7] not in {"--credential-stdin", "--request-stdin"})
    ):
        print(
            "usage: python -m agent_rocko.model_hub_download_worker file "
            "<url> <destination> <max_bytes> <expected_size|-> <sha256|-> "
            "[--credential-stdin]",
            file=sys.stderr,
        )
        return 2
    try:
        token = None
        url = argv[2]
        timeout_seconds = 86400
        if len(argv) == 8:
            limit = 16384 if argv[7] == "--request-stdin" else 1024
            credential_bytes = sys.stdin.buffer.read(limit + 1)
            if len(credential_bytes) > limit:
                raise ValueError("Invalid credential input.")
            credential = json.loads(credential_bytes)
            if argv[7] == "--request-stdin":
                if not isinstance(credential, dict) or set(credential) != {"url", "token", "timeout_seconds"}:
                    raise ValueError("Invalid private download request.")
                url = validate_download_url(credential["url"])
                timeout_seconds = credential["timeout_seconds"]
                if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= 86400:
                    raise ValueError("Invalid download time limit.")
                credential = {"token": credential["token"]}
            if (
                not isinstance(credential, dict)
                or set(credential) != {"token"}
                or (credential["token"] is not None and not isinstance(credential["token"], str))
            ):
                raise ValueError("Invalid credential input.")
            token = credential["token"]
            hugging_face_headers("https://huggingface.co", token)
        maximum = int(argv[4])
        expected_size = None if argv[5] == "-" else int(argv[5])
        expected_sha256 = None if argv[6] == "-" else argv[6]
        if maximum < 1 or expected_size is not None and not 0 <= expected_size <= maximum:
            raise ValueError("size boundary is invalid")
        if expected_sha256 is not None and (
            len(expected_sha256) != 64
            or any(character not in "0123456789abcdef" for character in expected_sha256)
        ):
            raise ValueError("expected SHA-256 is invalid")
        try:
            os.nice(10)
        except (AttributeError, OSError):
            pass
        try:
            available_cpus = sorted(os.sched_getaffinity(0))
            if available_cpus:
                os.sched_setaffinity(0, set(available_cpus[:2]))
        except (AttributeError, OSError):
            pass
        download(
            url,
            Path(argv[3]),
            maximum_bytes=maximum,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
            token=token,
            timeout_seconds=timeout_seconds,
        )
        return 0
    except KeyboardInterrupt:
        _emit("cancelled")
        return 130
    except BaseException as error:
        message = (
            "Check the saved token and model access on Hugging Face."
            if isinstance(error, urllib.error.HTTPError) and error.code in {401, 403}
            else error.public_message if isinstance(error, NotEnoughDiskSpace)
            else "Model download failed."
        )
        _emit("error", error_type=type(error).__name__, message=message)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
