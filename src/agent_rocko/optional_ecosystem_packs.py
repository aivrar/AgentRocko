"""Opt-in native Core ecosystem pack descriptors, presence probes, and 1-click installer.

A local deployment stores each installed pack under
``<state_root>/optional_ecosystem_packs/<pack_id>/`` with an ``install.json``
receipt containing ``schema_version`` (1), ``pack_id``, and ``payload`` (a
relative POSIX path to a nonempty regular file inside the pack directory).

Optional receipt fields (``license_accepted``, ``license``, ``version``,
``installed_at``, ``sha256``, ``entrypoint``) record explicit user license
acceptance and verification metadata. Legacy receipts without
``license_accepted: true`` remain recognized as present but report
``license_verified: false`` and ``preflight.status == "unverified_license"``.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import fnmatch
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows uses msvcrt
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX uses fcntl
    msvcrt = None  # type: ignore[assignment]

from ._native_model_paths import _is_link, is_regular_file, local_path, open_directory


_STATE_DIRECTORY = "optional_ecosystem_packs"
_STDLIB_URLOPEN = urllib.request.urlopen
_MAX_RECEIPT_BYTES = 4096
_MAX_API_BYTES = 4 * 1024 * 1024
_MAX_CHECKSUM_BYTES = 1024 * 1024
_MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB (>= 1 GiB cap)
_MAX_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
_MAX_ARCHIVE_MEMBERS = 4096
_MAX_TEST_OUTPUT_CHARS = 4096
_CHUNK_BYTES = 1024 * 1024
_SHA256_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_SHA256_LINE_RE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")
_ALLOWED_RECEIPT_KEYS = frozenset({
    "schema_version",
    "pack_id",
    "payload",
    "license_accepted",
    "license",
    "version",
    "installed_at",
    "sha256",
    "entrypoint",
})
_REQUIRED_RECEIPT_KEYS = frozenset({"schema_version", "pack_id", "payload"})
_DEFAULT_USER_AGENT = "Agent-Rocko-Ecosystem-Packs/1.0"
_CHECKSUM_PATTERNS = ("SHA256SUMS", "SHA256SUMS.txt", "checksums.txt", "*.sha256", "*.sha256sum")
_MAX_REDIRECTS = 5
_GITHUB_ORIGIN_HOSTS = frozenset({"api.github.com", "github.com"})
_ALLOWED_GITHUB_REDIRECT_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "codeload.github.com",
})
_PACK_LOCKS_GUARD = threading.Lock()
_PACK_LOCKS: dict[str, threading.Lock] = {}


class EcosystemPackCancelledError(RuntimeError):
    """Raised when an ecosystem pack operation is cancelled."""


@dataclass(frozen=True)
class _Pack:
    name: str
    repository: str
    license: str
    description: str
    install_method: str
    entrypoint: str
    git_url: str | None = None
    system_site_packages: bool = False
    smoke_import: str | None = None
    asset_patterns: tuple[str, ...] = ()
    checksum_patterns: tuple[str, ...] = _CHECKSUM_PATTERNS


_PACKS: dict[str, _Pack] = {
    "audio.overtone": _Pack(
        name="Overtone",
        repository="fakerybakery/overtone",
        license="Apache-2.0",
        description=(
            "48 kHz stereo bandwidth extension and codec restoration for TTS, "
            "Audio Edit & Finish, VME, and DAW."
        ),
        install_method="git_venv",
        entrypoint="overtone",
        git_url="https://github.com/fakerybakery/overtone.git",
        system_site_packages=True,
        smoke_import="overtone",
    ),
    "research.agent_reach": _Pack(
        name="Agent-Reach",
        repository="Panniantong/Agent-Reach",
        license="MIT",
        description=(
            "Public web and social research CLI for X/Twitter, Reddit, YouTube, "
            "and GitHub."
        ),
        install_method="git_venv",
        entrypoint="agent-reach",
        git_url="https://github.com/Panniantong/Agent-Reach.git",
        system_site_packages=False,
        smoke_import="agent_reach",
    ),
    "research.magic_scraper": _Pack(
        name="Magic Scraper",
        repository="Abomination81/magic-scraper",
        license="MIT",
        description="Local resumable structured web scraper to JSON or CSV.",
        install_method="git_venv",
        entrypoint="magic-scraper",
        git_url="https://github.com/Abomination81/magic-scraper.git",
        system_site_packages=False,
        smoke_import="magic_scraper",
    ),
    "browser.blood_browser": _Pack(
        name="Blood Browser",
        repository="context-dot-dev/blood-browser",
        license="MIT",
        description="Single-file headless browser with MCP and Playwright compatibility.",
        install_method="github_release_gz",
        entrypoint="bin/blood-browser",
        asset_patterns=(
            "blood-browser-linux-x64.gz",
            "blood-browser-*linux*x64*.gz",
            "blood-browser-*linux*amd64*.gz",
        ),
    ),
    "computer_use.noca": _Pack(
        name="NVIDIA NOCA",
        repository="NVIDIA/NOCA",
        license="Apache-2.0",
        description=(
            "NVIDIA Open Computer Agent for isolated desktop, browser, and "
            "terminal automation."
        ),
        install_method="github_release_tar",
        entrypoint="bin/noca",
        asset_patterns=(
            "noca_*_linux_amd64.tar.gz",
            "noca-controllers-linux-x86_64-*.tar.gz",
        ),
    ),
}


def _validate_relative_posix_path(raw: object, *, label: str = "payload") -> tuple[str, ...]:
    if not isinstance(raw, str) or any(char in raw for char in "\\:\0"):
        raise ValueError(f"Invalid local pack {label} path")
    path = PurePosixPath(raw)
    if (
        path.is_absolute()
        or not path.parts
        or raw != path.as_posix()
        or any(part in {".", ".."} or part.endswith((".", " ")) for part in path.parts)
        or path.parts == ("install.json",)
    ):
        raise ValueError(f"Invalid local pack {label} path")
    return path.parts


def _parse_receipt(receipt: object, pack_id: str, pack: _Pack) -> tuple[dict, tuple[str, ...], tuple[str, ...] | None]:
    if not isinstance(receipt, dict):
        raise ValueError("Invalid local pack receipt")
    keys = set(receipt)
    if not _REQUIRED_RECEIPT_KEYS.issubset(keys) or not keys.issubset(_ALLOWED_RECEIPT_KEYS):
        raise ValueError("Invalid local pack receipt")
    if type(receipt["schema_version"]) is not int or receipt["schema_version"] != 1:
        raise ValueError("Invalid local pack receipt")
    if receipt["pack_id"] != pack_id:
        raise ValueError("Invalid local pack receipt")
    payload_parts = _validate_relative_posix_path(receipt["payload"], label="payload")

    if "license_accepted" in receipt and type(receipt["license_accepted"]) is not bool:
        raise ValueError("Invalid local pack receipt")
    if "license" in receipt:
        lic = receipt["license"]
        if not isinstance(lic, str) or not lic or len(lic) > 128 or lic != pack.license:
            raise ValueError("Invalid local pack receipt")
    if "version" in receipt:
        ver = receipt["version"]
        if ver is not None and (not isinstance(ver, str) or not ver or len(ver) > 128):
            raise ValueError("Invalid local pack receipt")
    if "installed_at" in receipt:
        ts = receipt["installed_at"]
        if ts is not None and (not isinstance(ts, str) or not ts or len(ts) > 64):
            raise ValueError("Invalid local pack receipt")
    if "sha256" in receipt:
        digest = receipt["sha256"]
        if digest is not None and (not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None):
            raise ValueError("Invalid local pack receipt")

    entrypoint_parts: tuple[str, ...] | None = None
    if "entrypoint" in receipt and receipt["entrypoint"] is not None:
        entrypoint_parts = _validate_relative_posix_path(receipt["entrypoint"], label="entrypoint")

    return receipt, payload_parts, entrypoint_parts


def _verify_regular_file_in_dir(base_dir, parts: tuple[str, ...]) -> None:
    with ExitStack() as stack:
        current = base_dir
        for part in parts[:-1]:
            current = stack.enter_context(current.child(part))
        info = current.stat(parts[-1])
        if not is_regular_file(info) or info.st_size == 0:
            raise ValueError("Expected nonempty regular payload file")


def _inspect_pack_directory(directory_path: Path, pack_id: str, pack: _Pack) -> tuple[str, dict | None]:
    try:
        with open_directory(directory_path) as directory:
            with directory.regular_file("install.json") as receipt_file:
                raw = receipt_file.read(_MAX_RECEIPT_BYTES + 1)
            if len(raw) > _MAX_RECEIPT_BYTES:
                return "invalid_installation", None
            receipt, payload_parts, entrypoint_parts = _parse_receipt(
                json.loads(raw.decode("utf-8")), pack_id, pack
            )
            _verify_regular_file_in_dir(directory, payload_parts)
            if entrypoint_parts is not None and entrypoint_parts != payload_parts:
                _verify_regular_file_in_dir(directory, entrypoint_parts)
    except FileNotFoundError:
        return "not_installed", None
    except (OSError, ValueError, RecursionError):
        return "invalid_installation", None
    if receipt.get("license_accepted") is True:
        return "ready", receipt
    return "unverified_license", receipt


def _inspect_installation(pack_id: str, pack: _Pack, state_root: Path) -> tuple[str, dict | None]:
    return _inspect_pack_directory(state_root / _STATE_DIRECTORY / pack_id, pack_id, pack)


def _probe(pack_id: str, pack: _Pack, state_root: Path) -> dict:
    status, receipt = _inspect_installation(pack_id, pack, state_root)
    installed = status in {"ready", "unverified_license"}
    ready = status == "ready"
    license_evidence = (
        {
            "accepted": True,
            "license": receipt.get("license") or pack.license,
            "installed_at": receipt.get("installed_at"),
        }
        if ready and receipt is not None
        else None
    )
    return {
        "schema_version": 1,
        "pack_id": pack_id,
        "name": pack.name,
        "repository": pack.repository,
        "repository_url": f"https://github.com/{pack.repository}",
        "description": pack.description,
        "install_method": pack.install_method,
        "opt_in": True,
        "license": pack.license,
        "license_verified": ready,
        "license_evidence": license_evidence,
        "installed": installed,
        "version": receipt.get("version") if installed and receipt is not None else None,
        "sha256": receipt.get("sha256") if installed and receipt is not None else None,
        "entrypoint": (
            (receipt.get("entrypoint") or receipt.get("payload"))
            if installed and receipt is not None
            else None
        ),
        "installed_at": receipt.get("installed_at") if installed and receipt is not None else None,
        "preflight": {"ready": ready, "status": status},
    }


def _assert_no_symlinks_under(root: Path, target: Path) -> None:
    """Reject any symlink component on ``root`` or between ``root`` and ``target``."""
    try:
        rel = target.relative_to(root)
    except ValueError as exc:
        raise ValueError("Target path escapes state root") from exc
    current = root
    if current.exists():
        info = current.lstat()
        if _is_link(info):
            raise ValueError("Symbolic links are not allowed for ecosystem pack paths")
    for part in rel.parts:
        current = current / part
        if current.exists() or current.is_symlink():
            info = current.lstat()
            if _is_link(info):
                raise ValueError("Symbolic links are not allowed for ecosystem pack paths")


def _validate_https_url(url: object) -> str:
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 2048:
        raise ValueError("Only bounded https:// URLs are permitted")
    if any(ch in url for ch in ("\r", "\n", "\0", " ")):
        raise ValueError("URL contains unsafe characters")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Only valid https:// URLs with a hostname are permitted")
    return url


def _is_allowed_github_redirect_host(host: str) -> bool:
    low = host.lower()
    return low in _ALLOWED_GITHUB_REDIRECT_HOSTS or low.endswith(".githubusercontent.com")


class _BoundedHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, origin_host: str) -> None:
        super().__init__()
        self._origin_host = origin_host.lower()
        self._redirects = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._redirects += 1
        if self._redirects > _MAX_REDIRECTS:
            raise urllib.error.HTTPError(req.full_url, code, "Too many redirects", headers, fp)
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_https_url(resolved)
        old_host = (urllib.parse.urlsplit(req.full_url).hostname or "").lower()
        new_host = (urllib.parse.urlsplit(resolved).hostname or "").lower()
        if self._origin_host in _GITHUB_ORIGIN_HOSTS and not _is_allowed_github_redirect_host(new_host):
            raise ValueError(f"Disallowed redirect host '{new_host}' for GitHub release download")
        redirected = super().redirect_request(req, fp, code, msg, headers, resolved)
        if redirected is None:
            return None
        if new_host != old_host:
            for sensitive in ("Authorization", "authorization", "Cookie", "cookie"):
                redirected.headers.pop(sensitive, None)
                redirected.unredirected_hdrs.pop(sensitive, None)
        return redirected


def _http_open(url: str, *, headers: dict[str, str] | None = None, timeout_seconds: float = 60.0):
    safe_url = _validate_https_url(url)
    origin_host = urllib.parse.urlsplit(safe_url).hostname or ""
    req_headers = {"User-Agent": _DEFAULT_USER_AGENT}
    if headers:
        req_headers.update(headers)
    request = urllib.request.Request(safe_url, headers=req_headers, method="GET")
    if urllib.request.urlopen is not _STDLIB_URLOPEN:
        return urllib.request.urlopen(request, timeout=timeout_seconds)
    opener = urllib.request.build_opener(_BoundedHttpsRedirectHandler(origin_host))
    return opener.open(request, timeout=timeout_seconds)


def _read_bounded_bytes(response, *, max_bytes: int) -> bytes:
    declared = response.headers.get("Content-Length") if getattr(response, "headers", None) else None
    if declared is not None:
        try:
            if int(declared) > max_bytes:
                raise ValueError(f"Download size {declared} exceeds limit of {max_bytes} bytes")
        except ValueError as exc:
            if "exceeds limit" in str(exc):
                raise
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = response.read(min(_CHUNK_BYTES, max_bytes - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"Download exceeded limit of {max_bytes} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _download_to_file(
    url: str,
    destination: Path,
    *,
    timeout_seconds: float,
    max_bytes: int = _MAX_DOWNLOAD_BYTES,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[str, int]:
    if cancel_check is not None and cancel_check():
        raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
    digest = sha256()
    total = 0
    with _http_open(url, timeout_seconds=timeout_seconds) as response:
        declared = response.headers.get("Content-Length") if getattr(response, "headers", None) else None
        if declared is not None:
            try:
                if int(declared) > max_bytes:
                    raise ValueError(f"Download size {declared} exceeds limit of {max_bytes} bytes")
            except ValueError as exc:
                if "exceeds limit" in str(exc):
                    raise
        with destination.open("wb") as handle:
            while True:
                if cancel_check is not None and cancel_check():
                    raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
                chunk = response.read(_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Download exceeded limit of {max_bytes} bytes")
                digest.update(chunk)
                handle.write(chunk)
            handle.flush()
    if total == 0:
        raise ValueError("Downloaded release asset is empty")
    return digest.hexdigest(), total


def _fetch_github_release(repository: str, *, timeout_seconds: float) -> dict:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    latest_url = f"https://api.github.com/repos/{repository}/releases/latest"
    try:
        with _http_open(latest_url, headers=headers, timeout_seconds=timeout_seconds) as response:
            payload = json.loads(_read_bounded_bytes(response, max_bytes=_MAX_API_BYTES).decode("utf-8"))
        if isinstance(payload, dict) and isinstance(payload.get("assets"), list):
            return payload
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    list_url = f"https://api.github.com/repos/{repository}/releases?per_page=10"
    with _http_open(list_url, headers=headers, timeout_seconds=timeout_seconds) as response:
        releases = json.loads(_read_bounded_bytes(response, max_bytes=_MAX_API_BYTES).decode("utf-8"))
    if isinstance(releases, list):
        for release in releases:
            if isinstance(release, dict) and not release.get("draft") and release.get("assets"):
                return release
    raise ValueError(f"No published GitHub release with assets found for {repository}")


def _select_release_asset(release: dict, patterns: tuple[str, ...]) -> dict:
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("GitHub release has no assets list")
    for pattern in patterns:
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = asset.get("name")
            size = asset.get("size")
            url = asset.get("browser_download_url")
            if not isinstance(name, str) or not isinstance(url, str):
                continue
            # Never pick 0-byte placeholder archives (e.g. empty noca-cli.tar.gz).
            if isinstance(size, int) and size <= 0:
                continue
            if fnmatch.fnmatch(name, pattern):
                _validate_https_url(url)
                return asset
    raise ValueError(f"No matching non-empty release asset found for patterns: {', '.join(patterns)}")


def _select_checksum_asset(release: dict, asset_name: str, patterns: tuple[str, ...]) -> dict | None:
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    priority_patterns = (f"{asset_name}.sha256", f"{asset_name}.sha256sum", *patterns)
    for pattern in priority_patterns:
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = asset.get("name")
            size = asset.get("size")
            url = asset.get("browser_download_url")
            if not isinstance(name, str) or not isinstance(url, str) or name == asset_name:
                continue
            if isinstance(size, int) and (size <= 0 or size > _MAX_CHECKSUM_BYTES):
                continue
            if fnmatch.fnmatch(name, pattern):
                _validate_https_url(url)
                return asset
    return None


def _parse_expected_sha256(checksum_text: str, asset_name: str, checksum_asset_name: str) -> str:
    stripped = checksum_text.strip()
    if _SHA256_RE.fullmatch(stripped) and (
        checksum_asset_name.startswith(asset_name + ".") or checksum_asset_name.endswith(".sha256")
    ):
        return stripped.lower()
    for line in checksum_text.splitlines():
        match = _SHA256_LINE_RE.match(line)
        if not match:
            continue
        digest, raw_name = match.group(1).lower(), match.group(2).strip()
        normalized = raw_name.removeprefix("./")
        if normalized == asset_name or PurePosixPath(normalized).name == asset_name:
            return digest
    raise ValueError(f"Checksum asset {checksum_asset_name} does not contain a SHA-256 entry for {asset_name}")


def _verify_release_sha256(
    release: dict,
    asset: dict,
    actual_sha256: str,
    pack: _Pack,
    *,
    timeout_seconds: float,
    allow_unpinned_sha256: bool = False,
) -> None:
    asset_name = str(asset["name"])
    verified = False
    # Check GitHub API native digest field if present (format "sha256:<hex>").
    api_digest = asset.get("digest")
    if api_digest is not None:
        if not isinstance(api_digest, str) or not api_digest.startswith("sha256:"):
            raise ValueError(f"Unsupported or malformed digest metadata for {asset_name}")
        expected_api = api_digest.removeprefix("sha256:").strip().lower()
        if _SHA256_RE.fullmatch(expected_api) is None:
            raise ValueError(f"Malformed SHA-256 digest metadata for {asset_name}")
        if actual_sha256.lower() != expected_api:
            raise ValueError(
                f"SHA-256 mismatch for {asset_name}: expected {expected_api}, got {actual_sha256.lower()}"
            )
        verified = True

    checksum_asset = _select_checksum_asset(release, asset_name, pack.checksum_patterns)
    if checksum_asset is not None:
        with _http_open(checksum_asset["browser_download_url"], timeout_seconds=timeout_seconds) as response:
            text = _read_bounded_bytes(response, max_bytes=_MAX_CHECKSUM_BYTES).decode("utf-8")
        expected = _parse_expected_sha256(text, asset_name, str(checksum_asset["name"]))
        if actual_sha256.lower() != expected.lower():
            raise ValueError(
                f"SHA-256 mismatch for {asset_name}: expected {expected}, got {actual_sha256.lower()}"
            )
        verified = True

    if not verified and not allow_unpinned_sha256:
        raise ValueError(
            f"Missing SHA-256 digest or checksum asset for {asset_name}; unverified release binary refused"
        )


def _atomic_write_receipt(pack_dir: Path, receipt: dict) -> None:
    encoded = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if len(encoded) > _MAX_RECEIPT_BYTES:
        raise ValueError("Generated install.json receipt exceeds size limit")
    tmp_path = pack_dir / f".install.json.{uuid.uuid4().hex}.tmp"
    try:
        with tmp_path.open("wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, pack_dir / "install.json")
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _safe_extract_tar(
    archive_path: Path,
    destination: Path,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> list[Path]:
    extracted_files: list[Path] = []
    total_bytes = 0
    member_count = 0
    dest_resolved = destination.resolve()
    with tarfile.open(archive_path, mode="r:*") as archive:
        for member in archive.getmembers():
            if cancel_check is not None and cancel_check():
                raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
            member_count += 1
            if member_count > _MAX_ARCHIVE_MEMBERS:
                raise ValueError("Archive exceeds maximum member count")
            raw_name = member.name
            if not raw_name or raw_name in {".", "./"}:
                continue
            normalized_name = raw_name.removeprefix("./").rstrip("/")
            if not normalized_name:
                continue
            if "\\" in normalized_name or ":" in normalized_name or "\0" in normalized_name:
                raise ValueError(f"Unsafe archive member path: {raw_name}")
            posix = PurePosixPath(normalized_name)
            if posix.is_absolute() or any(part in {"", ".", ".."} for part in posix.parts):
                raise ValueError(f"Path traversal rejected in archive member: {raw_name}")
            if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                raise ValueError(f"Unsupported archive member type (symlink/link/device): {raw_name}")
            target = (destination / Path(*posix.parts)).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise ValueError(f"Archive member escapes destination: {raw_name}") from exc
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise ValueError(f"Unsupported archive member: {raw_name}")
            if member.size < 0 or total_bytes + member.size > _MAX_EXTRACTED_BYTES:
                raise ValueError("Archive extraction exceeds size limit")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"Could not extract archive member: {raw_name}")
            with source, target.open("wb") as out:
                while True:
                    if cancel_check is not None and cancel_check():
                        raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
                    chunk = source.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > _MAX_EXTRACTED_BYTES:
                        raise ValueError("Archive extraction exceeds size limit")
                    out.write(chunk)
            if os.name != "nt":
                os.chmod(target, 0o755 if (member.mode & 0o111) else 0o644)
            extracted_files.append(target)
    return extracted_files


def _locate_extracted_binary(extracted_files: list[Path], target_name: str) -> Path:
    allowed_names = {target_name, f"{target_name}.exe"} if os.name == "nt" else {target_name}
    exact = [
        p
        for p in extracted_files
        if p.name in allowed_names and p.is_file() and not p.is_symlink() and p.stat().st_size > 0
    ]
    if exact:
        exact.sort(
            key=lambda p: (
                0 if "bin" in p.parts else 1,
                0 if (os.name == "nt" or (p.stat().st_mode & 0o111)) else 1,
                len(p.parts),
                str(p),
            )
        )
        return exact[0]
    raise ValueError(f"Could not locate exact extracted executable '{target_name}' in release archive")


@contextmanager
def _pack_operation_lock(packs_root: Path, pack_id: str):
    packs_root.mkdir(parents=True, exist_ok=True)
    lock_key = str((packs_root / pack_id).resolve())
    with _PACK_LOCKS_GUARD:
        thread_lock = _PACK_LOCKS.get(lock_key)
        if thread_lock is None:
            thread_lock = threading.Lock()
            _PACK_LOCKS[lock_key] = thread_lock
    if not thread_lock.acquire(blocking=False):
        raise RuntimeError(f"Another operation is already in progress for ecosystem pack {pack_id}")
    lock_path = packs_root / f".{pack_id}.lock"
    if lock_path.is_symlink():
        thread_lock.release()
        raise ValueError("Symbolic links are not allowed for ecosystem pack lock files")
    handle = None
    file_locked = False
    try:
        handle = lock_path.open("a+b")
        if fcntl is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                file_locked = True
            except BlockingIOError as exc:
                raise RuntimeError(
                    f"Another process is already modifying ecosystem pack {pack_id}"
                ) from exc
        elif msvcrt is not None:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                file_locked = True
            except OSError as exc:
                raise RuntimeError(
                    f"Another process is already modifying ecosystem pack {pack_id}"
                ) from exc
        yield
    finally:
        if handle is not None:
            if file_locked:
                try:
                    if fcntl is not None:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                    elif msvcrt is not None:
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            try:
                handle.close()
            except OSError:
                pass
        thread_lock.release()


def _safe_env(work_tmp: Path) -> dict[str, str]:
    tmp_dir = work_tmp / "tmp"
    pip_cache = work_tmp / "pip-cache"
    xdg_cache = work_tmp / "xdg-cache"
    for folder in (tmp_dir, pip_cache, xdg_cache):
        folder.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["TMPDIR"] = str(tmp_dir)
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    env["PIP_CACHE_DIR"] = str(pip_cache)
    env["XDG_CACHE_HOME"] = str(xdg_cache)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    else:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _run_subprocess(
    argv: list[str],
    *,
    env: dict[str, str],
    timeout_seconds: float,
    cwd: Path | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> subprocess.CompletedProcess[str]:
    if cancel_check is not None and cancel_check():
        raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
    popen_kwargs: dict[str, object] = {}
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    else:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        argv,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **popen_kwargs,  # type: ignore[arg-type]
    )
    deadline = time.monotonic() + float(timeout_seconds)
    try:
        while True:
            if cancel_check is not None and cancel_check():
                _terminate_process_group(proc)
                raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_process_group(proc)
                raise subprocess.TimeoutExpired(argv, timeout_seconds)
            try:
                stdout, stderr = proc.communicate(timeout=min(0.25, remaining))
                return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                continue
    finally:
        if proc.poll() is None:
            _terminate_process_group(proc)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _install_release_pack(
    pack_id: str,
    pack: _Pack,
    packs_root: Path,
    pack_dir: Path,
    work_tmp: Path,
    *,
    timeout_seconds: float,
    allow_unpinned_sha256: bool = False,
    cancel_check: Callable[[], bool] | None = None,
) -> dict:
    if cancel_check is not None and cancel_check():
        raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
    release = _fetch_github_release(pack.repository, timeout_seconds=min(timeout_seconds, 60.0))
    asset = _select_release_asset(release, pack.asset_patterns)
    version = str(release.get("tag_name") or release.get("name") or "latest").strip()[:128] or "latest"
    archive_path = work_tmp / str(asset["name"])
    actual_sha256, _ = _download_to_file(
        asset["browser_download_url"],
        archive_path,
        timeout_seconds=timeout_seconds,
        max_bytes=_MAX_DOWNLOAD_BYTES,
        cancel_check=cancel_check,
    )
    _verify_release_sha256(
        release,
        asset,
        actual_sha256,
        pack,
        timeout_seconds=min(timeout_seconds, 60.0),
        allow_unpinned_sha256=allow_unpinned_sha256,
    )
    if cancel_check is not None and cancel_check():
        raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")

    staging = packs_root / f".staging-{pack_id}-{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)
    try:
        entrypoint_parts = _validate_relative_posix_path(pack.entrypoint, label="entrypoint")
        entrypoint_path = staging.joinpath(*entrypoint_parts)
        entrypoint_path.parent.mkdir(parents=True, exist_ok=True)

        if pack.install_method == "github_release_gz":
            extracted_bytes = 0
            with gzip.GzipFile(filename=archive_path, mode="rb") as gz_in, entrypoint_path.open("wb") as out:
                while True:
                    if cancel_check is not None and cancel_check():
                        raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
                    chunk = gz_in.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    extracted_bytes += len(chunk)
                    if extracted_bytes > _MAX_EXTRACTED_BYTES:
                        raise ValueError("Decompressed release binary exceeds size limit")
                    out.write(chunk)
            if extracted_bytes == 0:
                raise ValueError("Decompressed release binary is empty")
            if os.name != "nt":
                os.chmod(entrypoint_path, 0o755)
        elif pack.install_method == "github_release_tar":
            unpacked = staging / "dist"
            unpacked.mkdir(parents=True, exist_ok=True)
            files = _safe_extract_tar(archive_path, unpacked, cancel_check=cancel_check)
            located = _locate_extracted_binary(files, entrypoint_parts[-1])
            shutil.copy2(located, entrypoint_path)
            shutil.rmtree(unpacked, ignore_errors=True)
            if os.name != "nt":
                os.chmod(entrypoint_path, 0o755)
        else:
            raise ValueError(f"Unsupported release install method: {pack.install_method}")

        installed_at = datetime.now(timezone.utc).isoformat()
        receipt = {
            "schema_version": 1,
            "pack_id": pack_id,
            "payload": pack.entrypoint,
            "entrypoint": pack.entrypoint,
            "license": pack.license,
            "license_accepted": True,
            "version": version,
            "installed_at": installed_at,
            "sha256": actual_sha256,
        }
        _atomic_write_receipt(staging, receipt)

        if cancel_check is not None and cancel_check():
            raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")

        backup = None
        if pack_dir.exists():
            backup = packs_root / f".backup-{pack_id}-{uuid.uuid4().hex}"
            os.replace(pack_dir, backup)
        try:
            os.replace(staging, pack_dir)
        except BaseException:
            if backup is not None and backup.exists() and not pack_dir.exists():
                os.replace(backup, pack_dir)
            raise
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        return receipt
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _venv_bin_dir(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts" if os.name == "nt" else "bin")


def _venv_python_path(venv_dir: Path) -> Path:
    bin_dir = _venv_bin_dir(venv_dir)
    if os.name == "nt":
        return bin_dir / "python.exe"
    return bin_dir / "python"


def _write_venv_launcher(pack_dir: Path, pack: _Pack) -> str:
    module_name = pack.smoke_import or pack.entrypoint.replace("-", "_")
    if os.name == "nt":
        launcher_rel = f"bin/{pack.entrypoint}.cmd"
        launcher_path = pack_dir / "bin" / f"{pack.entrypoint}.cmd"
        launcher_path.parent.mkdir(parents=True, exist_ok=True)
        script = f'@echo off\r\n"%~dp0..\\venv\\Scripts\\python.exe" -m {module_name} %*\r\n'
        launcher_path.write_text(script, encoding="utf-8")
        return launcher_rel
    launcher_rel = f"bin/{pack.entrypoint}"
    launcher_path = pack_dir / "bin" / pack.entrypoint
    launcher_path.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "#!/bin/sh\n"
        'DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"\n'
        f'exec "$DIR/venv/bin/python" -m {module_name} "$@"\n'
    )
    launcher_path.write_text(script, encoding="utf-8")
    os.chmod(launcher_path, 0o755)
    return launcher_rel


def _relocate_staged_venv(staging: Path, pack_dir: Path) -> None:
    staging_str = str(staging)
    final_str = str(pack_dir)
    staging_bytes = staging_str.encode("utf-8")
    venv_dir = staging / "venv"
    candidates: list[Path] = [venv_dir / "pyvenv.cfg"]
    bin_dir = _venv_bin_dir(venv_dir)
    if bin_dir.is_dir():
        candidates.extend(p for p in bin_dir.iterdir() if p.is_file() and not p.is_symlink())
    for item in candidates:
        if not item.is_file() or item.is_symlink():
            continue
        try:
            if item.stat().st_size > 2 * 1024 * 1024:
                continue
            raw = item.read_bytes()
        except OSError:
            continue
        # Only rewrite UTF-8 text files (never binary .exe wrappers).
        if b"\x00" in raw or staging_bytes not in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        item.write_text(text.replace(staging_str, final_str), encoding="utf-8")


def _install_git_venv_pack(
    pack_id: str,
    pack: _Pack,
    packs_root: Path,
    pack_dir: Path,
    work_tmp: Path,
    *,
    timeout_seconds: float,
    cancel_check: Callable[[], bool] | None = None,
) -> dict:
    if not pack.git_url:
        raise ValueError(f"Pack {pack_id} is missing git_url")
    _validate_https_url(pack.git_url)
    env = _safe_env(work_tmp)
    staging = packs_root / f".staging-{pack_id}-{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)

    try:
        repo_dir = staging / "repo"
        venv_dir = staging / "venv"
        cancel_kw = {"cancel_check": cancel_check} if cancel_check is not None else {}

        clone = _run_subprocess(
            ["git", "clone", "--depth", "1", pack.git_url, str(repo_dir)],
            env=env,
            timeout_seconds=timeout_seconds,
            **cancel_kw,
        )
        if clone.returncode != 0:
            detail = (clone.stderr or clone.stdout or "").strip()[:500]
            raise RuntimeError(f"git clone failed for {pack.repository}: {detail}")

        rev = _run_subprocess(
            ["git", "-C", str(repo_dir), "rev-parse", "--short", "HEAD"],
            env=env,
            timeout_seconds=min(timeout_seconds, 30.0),
            **cancel_kw,
        )
        version = (rev.stdout or "").strip()[:64] if rev.returncode == 0 else ""
        version = version or "git"

        venv_cmd = [sys.executable, "-m", "venv"]
        if pack.system_site_packages:
            venv_cmd.append("--system-site-packages")
        venv_cmd.append(str(venv_dir))
        venv_res = _run_subprocess(
            venv_cmd,
            env=env,
            timeout_seconds=min(timeout_seconds, 120.0),
            **cancel_kw,
        )
        if venv_res.returncode != 0:
            detail = (venv_res.stderr or venv_res.stdout or "").strip()[:500]
            raise RuntimeError(f"venv creation failed for {pack_id}: {detail}")

        venv_python = _venv_python_path(venv_dir)
        has_package = any(
            (repo_dir / marker).is_file() for marker in ("pyproject.toml", "setup.py", "setup.cfg")
        )
        has_requirements = (repo_dir / "requirements.txt").is_file()
        if has_package:
            pip_cmd = [str(venv_python), "-m", "pip", "install", "--no-input", str(repo_dir)]
        elif has_requirements:
            pip_cmd = [
                str(venv_python),
                "-m",
                "pip",
                "install",
                "--no-input",
                "-r",
                str(repo_dir / "requirements.txt"),
            ]
        else:
            pip_cmd = [str(venv_python), "-m", "pip", "install", "--no-input", str(repo_dir)]

        pip_res = _run_subprocess(
            pip_cmd,
            env=env,
            timeout_seconds=timeout_seconds,
            **cancel_kw,
        )
        if pip_res.returncode != 0:
            detail = (pip_res.stderr or pip_res.stdout or "").strip()[:500]
            raise RuntimeError(f"pip install failed for {pack_id}: {detail}")

        _relocate_staged_venv(staging, pack_dir)

        # Prefer a regular non-symlink console script generated inside venv/bin (or Scripts).
        bin_dir = _venv_bin_dir(venv_dir)
        candidates = (
            [bin_dir / f"{pack.entrypoint}.exe", bin_dir / pack.entrypoint]
            if os.name == "nt"
            else [bin_dir / pack.entrypoint]
        )
        payload_rel: str | None = None
        for candidate in candidates:
            if candidate.exists() and not candidate.is_symlink():
                info = candidate.lstat()
                if is_regular_file(info) and info.st_size > 0:
                    payload_rel = candidate.relative_to(staging).as_posix()
                    if os.name != "nt":
                        os.chmod(candidate, 0o755)
                    break
        if payload_rel is None:
            payload_rel = _write_venv_launcher(staging, pack)

        payload_sha256 = _file_sha256(staging / Path(*PurePosixPath(payload_rel).parts))
        installed_at = datetime.now(timezone.utc).isoformat()
        receipt = {
            "schema_version": 1,
            "pack_id": pack_id,
            "payload": payload_rel,
            "entrypoint": payload_rel,
            "license": pack.license,
            "license_accepted": True,
            "version": version,
            "installed_at": installed_at,
            "sha256": payload_sha256,
        }
        _atomic_write_receipt(staging, receipt)

        if cancel_check is not None and cancel_check():
            raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")

        backup = None
        if pack_dir.exists():
            backup = packs_root / f".backup-{pack_id}-{uuid.uuid4().hex}"
            os.replace(pack_dir, backup)
        try:
            os.replace(staging, pack_dir)
        except BaseException:
            if backup is not None and backup.exists() and not pack_dir.exists():
                os.replace(backup, pack_dir)
            raise
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        return receipt
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _has_pending_pack_artifacts(pack_id: str, root: Path) -> bool:
    packs_root = root / _STATE_DIRECTORY
    if packs_root.is_dir() and not packs_root.is_symlink():
        prefixes = (f".backup-{pack_id}-", f".staging-{pack_id}-")
        try:
            for child in packs_root.iterdir():
                if child.name.startswith(prefixes):
                    return True
        except OSError:
            pass
    tmp_parent = root / "tmp" / _STATE_DIRECTORY
    if tmp_parent.is_dir() and not tmp_parent.is_symlink():
        prefix = f"install-{pack_id}-"
        try:
            for child in tmp_parent.iterdir():
                if child.name.startswith(prefix):
                    return True
        except OSError:
            pass
    return False


def _recover_pack_artifacts(pack_id: str, pack: _Pack, root: Path) -> None:
    """Recover newest valid .backup-<pack_id>-* if pack_dir is absent and prune stale staging/backup/tmp dirs.

    Caller MUST hold ``_pack_operation_lock(packs_root, pack_id)``.
    """
    packs_root = root / _STATE_DIRECTORY
    pack_dir = packs_root / pack_id
    if packs_root.is_dir() and not packs_root.is_symlink():
        backup_prefix = f".backup-{pack_id}-"
        staging_prefix = f".staging-{pack_id}-"
        backups: list[Path] = []
        stagings: list[Path] = []
        try:
            for child in packs_root.iterdir():
                if child.is_symlink():
                    continue
                if child.name.startswith(backup_prefix) and child.is_dir():
                    backups.append(child)
                elif child.name.startswith(staging_prefix) and child.is_dir():
                    stagings.append(child)
        except OSError:
            backups = []
            stagings = []

        def _mtime_key(p: Path) -> tuple[int, str]:
            try:
                return (p.lstat().st_mtime_ns, p.name)
            except OSError:
                return (0, p.name)

        backups.sort(key=_mtime_key, reverse=True)
        protected_backups: set[Path] = set()
        if not pack_dir.exists() and not pack_dir.is_symlink():
            for candidate in backups:
                status, _ = _inspect_pack_directory(candidate, pack_id, pack)
                if status in {"ready", "unverified_license"}:
                    try:
                        os.replace(candidate, pack_dir)
                    except OSError:
                        protected_backups.add(candidate)
                        continue
                    break

        for staged in stagings:
            shutil.rmtree(staged, ignore_errors=True)
        for leftover in backups:
            if not leftover.exists() or leftover in protected_backups:
                continue
            if pack_dir.exists():
                shutil.rmtree(leftover, ignore_errors=True)
            else:
                status, _ = _inspect_pack_directory(leftover, pack_id, pack)
                if status not in {"ready", "unverified_license"}:
                    shutil.rmtree(leftover, ignore_errors=True)

    tmp_parent = root / "tmp" / _STATE_DIRECTORY
    if tmp_parent.is_dir() and not tmp_parent.is_symlink():
        tmp_prefix = f"install-{pack_id}-"
        try:
            for child in list(tmp_parent.iterdir()):
                if not child.is_symlink() and child.is_dir() and child.name.startswith(tmp_prefix):
                    shutil.rmtree(child, ignore_errors=True)
        except OSError:
            pass


def _maybe_recover_pack(pack_id: str, pack: _Pack, root: Path) -> None:
    if not _has_pending_pack_artifacts(pack_id, root):
        return
    packs_root = root / _STATE_DIRECTORY
    try:
        _assert_no_symlinks_under(root, packs_root / pack_id)
        with _pack_operation_lock(packs_root, pack_id):
            _recover_pack_artifacts(pack_id, pack, root)
    except (RuntimeError, OSError, ValueError):
        return


def list_optional_ecosystem_packs(state_root: Path) -> list[dict]:
    """List the 5 native Core opt-in packs and inspect their local presence off C:."""
    root = local_path(state_root, off_c_drive=True)
    results: list[dict] = []
    for pack_id, pack in _PACKS.items():
        _maybe_recover_pack(pack_id, pack, root)
        results.append(_probe(pack_id, pack, root))
    return results


def probe_optional_ecosystem_pack(pack_id: str, state_root: Path) -> dict:
    """Inspect one known pack. An unknown pack ID raises KeyError."""
    pack = _PACKS[pack_id]
    root = local_path(state_root, off_c_drive=True)
    _maybe_recover_pack(pack_id, pack, root)
    return _probe(pack_id, pack, root)


def resolve_optional_ecosystem_pack_bin(pack_id: str, state_root: Path) -> Path | None:
    """Return the verified entrypoint path for a ready pack, or None if not ready."""
    pack = _PACKS[pack_id]
    root = local_path(state_root, off_c_drive=True)
    _maybe_recover_pack(pack_id, pack, root)
    status, receipt = _inspect_installation(pack_id, pack, root)
    if status != "ready" or receipt is None:
        return None
    rel = receipt.get("entrypoint") or receipt["payload"]
    parts = _validate_relative_posix_path(rel, label="entrypoint")
    return root / _STATE_DIRECTORY / pack_id / Path(*parts)


def install_optional_ecosystem_pack(
    pack_id: str,
    state_root: Path,
    *,
    accept_license: bool = False,
    timeout_seconds: int = 600,
    allow_unpinned_sha256: bool = False,
    cancel_check: Callable[[], bool] | None = None,
) -> dict:
    """Download, verify, and install one native Core optional ecosystem pack off C:."""
    pack = _PACKS[pack_id]
    root = local_path(state_root, off_c_drive=True)
    if accept_license is not True:
        raise ValueError(
            f"Explicit license acceptance ({pack.license}) is required to install {pack_id}"
        )
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 1 <= timeout_seconds <= 3600:
        raise ValueError("timeout_seconds must be between 1 and 3600")
    if type(allow_unpinned_sha256) is not bool:
        raise ValueError("allow_unpinned_sha256 must be boolean")

    packs_root = root / _STATE_DIRECTORY
    pack_dir = packs_root / pack_id
    tmp_parent = root / "tmp" / _STATE_DIRECTORY
    _assert_no_symlinks_under(root, pack_dir)
    _assert_no_symlinks_under(root, tmp_parent)
    with _pack_operation_lock(packs_root, pack_id):
        _recover_pack_artifacts(pack_id, pack, root)
        if cancel_check is not None and cancel_check():
            raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
        work_tmp = tmp_parent / f"install-{pack_id}-{uuid.uuid4().hex}"
        work_tmp.mkdir(parents=True, exist_ok=False)
        try:
            if pack.install_method in {"github_release_gz", "github_release_tar"}:
                _install_release_pack(
                    pack_id,
                    pack,
                    packs_root,
                    pack_dir,
                    work_tmp,
                    timeout_seconds=float(timeout_seconds),
                    allow_unpinned_sha256=allow_unpinned_sha256,
                    cancel_check=cancel_check,
                )
            elif pack.install_method == "git_venv":
                _install_git_venv_pack(
                    pack_id,
                    pack,
                    packs_root,
                    pack_dir,
                    work_tmp,
                    timeout_seconds=float(timeout_seconds),
                    cancel_check=cancel_check,
                )
            else:
                raise ValueError(f"Unsupported install method: {pack.install_method}")
        finally:
            shutil.rmtree(work_tmp, ignore_errors=True)
        return _probe(pack_id, pack, root)


def remove_optional_ecosystem_pack(
    pack_id: str,
    state_root: Path,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> dict:
    """Safely remove one installed optional ecosystem pack directory off C:."""
    pack = _PACKS[pack_id]
    root = local_path(state_root, off_c_drive=True)
    packs_root = root / _STATE_DIRECTORY
    pack_dir = packs_root / pack_id
    _assert_no_symlinks_under(root, pack_dir)
    with _pack_operation_lock(packs_root, pack_id):
        _recover_pack_artifacts(pack_id, pack, root)
        if cancel_check is not None and cancel_check():
            raise EcosystemPackCancelledError("Ecosystem pack operation cancelled")
        if not pack_dir.exists():
            return {
                "pack_id": pack_id,
                "removed": False,
                "status": "not_installed",
                "pack": _probe(pack_id, pack, root),
            }
        info = pack_dir.lstat()
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError("Expected a regular pack directory without symbolic links")
        shutil.rmtree(pack_dir)
        return {
            "pack_id": pack_id,
            "removed": True,
            "status": "removed",
            "pack": _probe(pack_id, pack, root),
        }


def _bounded_output(stdout: str | None, stderr: str | None) -> str:
    combined = "\n".join(part.strip() for part in (stdout or "", stderr or "") if part and part.strip())
    if len(combined) > _MAX_TEST_OUTPUT_CHARS:
        return combined[: _MAX_TEST_OUTPUT_CHARS - 3] + "..."
    return combined


def test_optional_ecosystem_pack(
    pack_id: str,
    state_root: Path,
    *,
    timeout_seconds: int = 30,
    cancel_check: Callable[[], bool] | None = None,
) -> dict:
    """Verify payload and execute a bounded smoke check for one installed pack."""
    pack = _PACKS[pack_id]
    root = local_path(state_root, off_c_drive=True)
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 1 <= timeout_seconds <= 300:
        raise ValueError("timeout_seconds must be between 1 and 300")
    info = _probe(pack_id, pack, root)
    if not info["installed"] or not info["preflight"]["ready"]:
        return {
            "ok": False,
            "pack_id": pack_id,
            "returncode": -1,
            "output": f"Pack is not ready ({info['preflight']['status']})",
        }
    binary = resolve_optional_ecosystem_pack_bin(pack_id, root)
    if binary is None:
        return {
            "ok": False,
            "pack_id": pack_id,
            "returncode": -1,
            "output": "Pack entrypoint could not be resolved",
        }

    pack_dir = root / _STATE_DIRECTORY / pack_id
    work_tmp = root / "tmp" / _STATE_DIRECTORY / f"test-{pack_id}-{uuid.uuid4().hex}"
    work_tmp.mkdir(parents=True, exist_ok=True)
    try:
        env = _safe_env(work_tmp)
        commands: list[list[str]] = []
        if pack.install_method == "git_venv":
            venv_python = _venv_python_path(pack_dir / "venv")
            in_venv = (
                binary.parent == _venv_bin_dir(pack_dir / "venv")
                and binary.name != venv_python.name
            )
            if in_venv:
                commands.append([str(binary), "--help"])
                commands.append([str(binary), "--version"])
            if pack.smoke_import and venv_python.exists():
                commands.append(
                    [str(venv_python), "-c", f"import {pack.smoke_import}; print('{pack.smoke_import} ok')"]
                )
            if not commands:
                commands.append([str(binary), "--help"])
        else:
            commands.append([str(binary), "--version"])
            commands.append([str(binary), "--help"])

        last_returncode = -1
        last_output = ""
        cancel_kw = {"cancel_check": cancel_check} if cancel_check is not None else {}
        for cmd in commands:
            try:
                completed = _run_subprocess(
                    cmd,
                    env=env,
                    timeout_seconds=float(timeout_seconds),
                    **cancel_kw,
                )
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "pack_id": pack_id,
                    "returncode": -1,
                    "output": f"Smoke test timed out after {timeout_seconds}s",
                }
            except OSError as exc:
                last_returncode = -1
                last_output = str(exc)
                continue
            last_returncode = completed.returncode
            last_output = _bounded_output(completed.stdout, completed.stderr)
            if completed.returncode == 0:
                return {
                    "ok": True,
                    "pack_id": pack_id,
                    "returncode": 0,
                    "output": last_output or "ok",
                }
        return {
            "ok": False,
            "pack_id": pack_id,
            "returncode": last_returncode,
            "output": last_output or "Smoke check exited with non-zero status",
        }
    finally:
        shutil.rmtree(work_tmp, ignore_errors=True)


test_optional_ecosystem_pack.__test__ = False
