"""Optional direct-to-part Xet transport for an isolated Hub worker."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from .hugging_face_access import hugging_face_headers


def _hf_origin(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https"
            and parsed.hostname == "huggingface.co"
            and parsed.port in {None, 443}
            and parsed.username is None
            and parsed.password is None
            and not parsed.fragment
        )
    except ValueError:
        return False


def try_xet_download(
    url: str,
    destination: Path,
    *,
    maximum_bytes: int,
    expected_size: int | None,
    expected_sha256: str | None,
    token: str | None,
    hash_prefix,
    emit,
    rejected,
    deadline: float | None = None,
) -> bool:
    def fallback(reason: str) -> bool:
        emit("transport", transport="https", reason=reason)
        return False

    if expected_size is None or expected_sha256 is None:
        return fallback("reviewed_size_or_sha256_unavailable")
    if not 0 <= expected_size <= maximum_bytes:
        raise rejected("Xet size exceeds the reviewed boundary")
    if expected_size == 0:
        return fallback("empty_file")
    if re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise rejected("Invalid reviewed SHA-256")
    if not _hf_origin(url):
        return fallback("reviewed_url_not_exact_hugging_face_origin")
    parsed = urlsplit(url)
    match = re.fullmatch(
        r"/[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*/resolve/([0-9a-fA-F]{40})/(.+)",
        parsed.path,
    )
    if match is None or parsed.query not in {"", "download=true"}:
        return fallback("reviewed_url_not_exact_commit_resolve")

    def remaining() -> float:
        if deadline is None:
            return float("inf")
        left = deadline - time.monotonic()
        if left <= 0:
            raise rejected("download exceeded its time limit")
        return left

    # As on the HTTPS path: no ambient proxy and no endpoint override. This is
    # the isolated download process, so its environment is its own.
    for name in ("HF_ENDPOINT", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                 "http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(name, None)

    # Set these before either optional SDK imports its environment settings.
    os.environ.update({
        "HF_DEBUG": "0",
        "HF_HUB_VERBOSITY": "error",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "HF_XET_HIGH_PERFORMANCE": "0",
        "HF_XET_NUM_CONCURRENT_RANGE_GETS": "4",
        "HF_XET_CHUNK_CACHE_SIZE_BYTES": "0",
        "HF_XET_SHARD_CACHE_SIZE_LIMIT": "0",
        "HF_XET_CACHE": str(destination.parent.resolve() / ".agent-rocko-xet"),
    })
    try:
        import hf_xet  # noqa: F401
        from huggingface_hub import get_hf_file_metadata
        from huggingface_hub.file_download import xet_get
        from tqdm.auto import tqdm
    except ModuleNotFoundError as error:
        if error.name not in {"hf_xet", "huggingface_hub"}:
            raise
        return fallback("optional_xet_packages_absent")

    metadata = get_hf_file_metadata(
        url, token=token if token is not None else False, timeout=min(20, remaining())
    )
    if metadata.commit_hash != match.group(1):
        raise rejected("Hub metadata commit differs from the review")
    if type(metadata.size) is not int or metadata.size != expected_size:
        raise rejected("Hub metadata size differs from the review")
    if metadata.etag != expected_sha256:
        raise rejected("Hub metadata digest differs from the review")
    if metadata.xet_file_data is None:
        return fallback("reviewed_file_is_not_xet")
    route = metadata.xet_file_data.refresh_route
    if not isinstance(route, str) or not _hf_origin(route):
        raise rejected("Invalid Xet credential refresh origin")

    part = destination.with_name(destination.name + ".part")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if part.exists() and part.stat().st_size > expected_size:
        raise rejected("Partial file exceeds the reviewed size boundary")
    last_progress = float("-inf")

    class Progress(tqdm):
        def __init__(self, *args, **kwargs):
            # SDK error verbosity may otherwise disable progress accounting.
            kwargs["disable"] = False
            super().__init__(*args, **kwargs)

        def display(self, *args, **kwargs):
            return None

        def update(self, n=1):
            nonlocal last_progress
            result = super().update(n)
            remaining()  # Raises once the download's time limit has passed.
            now = time.monotonic()
            if (
                str(self.desc).endswith(": reconstructing file")
                and now - last_progress >= 1.0
            ):
                emit(
                    "progress",
                    bytes_downloaded=int(self.n),
                    expected_size=expected_size,
                    phase="reconstructing_file",
                )
                last_progress = now
            return result

    remaining()
    emit("transport", transport="xet", reason="reviewed_xet_metadata_validated")
    xet_get(
        incomplete_path=part,
        xet_file_data=metadata.xet_file_data,
        headers=hugging_face_headers(url, token),
        expected_size=expected_size,
        displayed_filename=destination.name,
        tqdm_class=Progress,
    )
    size = part.stat().st_size
    if size != expected_size or size > maximum_bytes:
        raise rejected("Xet file size differs from the review")
    digest = hash_prefix(part).hexdigest()
    if digest != expected_sha256:
        raise rejected("Xet file digest differs from the review")
    os.replace(part, destination)
    return True
