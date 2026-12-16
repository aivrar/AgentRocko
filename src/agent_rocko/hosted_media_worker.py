"""One owned media HTTP job. The native process runner owns hard cancellation."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import time

from .bounded_json import read_bounded_json
from .hosted_media_contracts import MAX_IMAGE_BYTES, MAX_VIDEO_BYTES, PROVIDER_ROOTS
from . import hosted_media_transport as http
from .provider_credentials import ProviderCredentialAuthority
from .harness_artifacts import _fsync_directory


def write_record(root, name, value):
    temporary = root / (name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, allow_nan=False, separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, root / name)
    _fsync_directory(root)


def remote_id(value):
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,240}", value) is None:
        raise ValueError("Provider omitted a valid remote request identity")
    return value


def image_type(path):
    with path.open("rb") as source:
        head = source.read(16)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("Provider output is not a supported image")


def execute(root, document, *, transport=http, monotonic=time.monotonic, sleep=time.sleep):
    request = document["request"]
    provider = request["provider"]
    key = ProviderCredentialAuthority(document["vault_root"]).get_for_endpoint(
        request["credential_ref"], provider=provider, base_url=PROVIDER_ROOTS[provider])
    if not key:
        raise ValueError("Save the selected provider API key before generating media")
    deadline = monotonic() + request["timeout_seconds"]
    kwargs = {"deadline": deadline, "cancelled": lambda: False}
    files = []
    for source in document["sources"]:
        name = source["file"]
        if not isinstance(name, str) or re.fullmatch(r"input-[0-9]{1,2}", name) is None:
            raise ValueError("Media source is not an owned input")
        path = root / "inputs" / name
        if path.is_symlink() or path.resolve(strict=True).parent != (root / "inputs").resolve(strict=True):
            raise ValueError("Media source escaped its owned directory")
        files.append((path, source["media_type"]))
    uploaded = []
    settings = request["settings"]
    remote = document.get("resume_request_id")

    def phase(name, **detail):
        write_record(root, "progress.json", {"schema_version": 1, "operation_id": document["operation_id"],
                    "phase": name, "remote_request_id": remote, "uploaded_file_ids": list(uploaded), **detail})

    def call(method, path, payload=None):
        return transport.request_json(provider, method, path, key, payload=payload, **kwargs)

    try:
        if not remote:
            phase("preparing")
            inputs = []
            if provider == "xai":
                for path, mime in files:
                    phase("uploading")
                    response = transport.request_multipart(provider, "/files", key,
                        fields=[("purpose", "assistants"), ("expires_after", 3600)],
                        files=[("file", path, mime)], **kwargs)
                    file_id = remote_id(response.get("id"))
                    uploaded.append(file_id)
                    phase("uploading")
                    inputs.append({"file_id": file_id})
            payload = {"model": request["model"], "prompt": request["prompt"]}
            mode = request["mode"]
            phase("submitting")  # Persist before any potentially billable call.
            if request["kind"] == "image":
                if provider == "openai":
                    payload.update({k: v for k, v in settings.items() if k != "count"})
                    payload["n"] = settings["count"]
                    if mode == "edit":
                        response = transport.request_multipart(provider, "/images/edits", key,
                            fields=list(payload.items()), files=[("image[]", path, mime) for path, mime in files], **kwargs)
                    else:
                        response = call("POST", "/images/generations", payload)
                else:
                    payload.update({"n": settings["count"], "response_format": "b64_json",
                                    "aspect_ratio": settings["aspect_ratio"], "resolution": settings["resolution"]})
                    if mode == "edit":
                        payload["image" if len(inputs) == 1 else "images"] = inputs[0] if len(inputs) == 1 else inputs
                    response = call("POST", "/images/edits" if mode == "edit" else "/images/generations", payload)
            else:
                endpoint = "/videos/generations"
                if mode in {"generate", "image_to_video", "reference_to_video"}:
                    payload.update(settings)
                if mode == "image_to_video":
                    payload["image"] = inputs[0]
                elif mode == "reference_to_video":
                    payload["reference_images"] = inputs
                elif mode in {"edit", "extend"}:
                    endpoint = "/videos/edits" if mode == "edit" else "/videos/extensions"
                    payload["video"] = inputs[0]
                    if mode == "extend":
                        payload["duration"] = settings["duration"]
                response = call("POST", endpoint, payload)
                remote = remote_id(response.get("request_id"))
                phase("polling")
        outputs = []
        if request["kind"] == "video":
            remote = remote_id(remote)
            failures = 0
            while True:
                if monotonic() >= deadline:
                    raise TimeoutError("Video generation deadline exceeded")
                try:
                    response = call("GET", "/videos/" + remote)
                    failures = 0
                except (http.HostedMediaHTTPError, OSError) as error:
                    if (
                        isinstance(error, InterruptedError)
                        or (isinstance(error, http.HostedMediaHTTPError) and not error.retryable)
                        or failures >= 3
                        or monotonic() >= deadline
                    ):
                        raise
                    failures += 1
                    phase("polling", polling_retry=failures)
                    sleep(min(5 * failures, max(0, deadline - monotonic())))
                    continue
                status = response.get("status")
                if status == "done":
                    break
                if status in {"failed", "expired"}:
                    raise ValueError(f"Video provider reported {status}")
                if status != "pending":
                    raise ValueError("Video provider returned an unknown job status")
                sleep(min(5, max(0, deadline - monotonic())))
            phase("downloading")
            video = response.get("video")
            if not isinstance(video, dict) or response.get("respect_moderation") is False or video.get("respect_moderation") is False:
                raise ValueError("Video provider did not return a usable output")
            path = root / "output-0"
            transport.download_xai_asset(video.get("url"), path, maximum=MAX_VIDEO_BYTES, **kwargs)
            with path.open("rb") as stream:
                if stream.read(12)[4:8] != b"ftyp":
                    raise ValueError("Provider output is not an MP4 video")
            outputs.append((path, "video/mp4"))
        else:
            phase("saving")
            rows = response.get("data")
            if not isinstance(rows, list) or len(rows) != settings["count"]:
                raise ValueError("Provider image count differs from the request")
            for index, item in enumerate(rows):
                if not isinstance(item, dict):
                    raise ValueError("Provider image result is invalid")
                path = root / f"output-{index}"
                encoded = item.get("b64_json")
                if isinstance(encoded, str):
                    if not encoded or len(encoded) > ((MAX_IMAGE_BYTES + 2) // 3) * 4:
                        raise ValueError("Provider image exceeds its byte bound")
                    if "=" in encoded[:-2]:
                        raise ValueError("Provider image contains invalid base64 padding")
                    with path.open("xb") as output:
                        # Decode chunks aligned on base64 groups; never duplicate
                        # every returned image as an additional in-memory bytes list.
                        observed = 0
                        for start in range(0, len(encoded), 256 * 1024):
                            block = base64.b64decode(encoded[start:start + 256 * 1024], validate=True)
                            observed += len(block)
                            if observed > MAX_IMAGE_BYTES:
                                raise ValueError("Provider image exceeds its byte bound")
                            output.write(block)
                elif provider == "xai" and isinstance(item.get("url"), str):
                    transport.download_xai_asset(item["url"], path, maximum=MAX_IMAGE_BYTES, **kwargs)
                else:
                    raise ValueError("Provider did not return a supported image result")
                outputs.append((path, image_type(path)))
        receipt = []
        for path, mime in outputs:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            receipt.append({"file": path.name, "media_type": mime, "size_bytes": path.stat().st_size, "sha256": digest})
        write_record(root, "result.json", {"schema_version": 1, "operation_id": document["operation_id"],
                     "remote_request_id": remote, "outputs": receipt})
        phase("generated")
    finally:
        failed_cleanup = []
        for file_id in uploaded:
            try:
                transport.request_json(provider, "DELETE", "/files/" + file_id, key,
                    deadline=time.monotonic() + 10, cancelled=lambda: False)
            except (OSError, ValueError, TimeoutError, http.HostedMediaHTTPError):
                failed_cleanup.append(file_id)
        if failed_cleanup:
            write_record(root, "remote-cleanup.json", {"file_ids": failed_cleanup, "expires_after_seconds": 3600})


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-root", required=True)
    args = parser.parse_args(argv)
    root = Path(args.job_root).resolve(strict=True)
    document = read_bounded_json(root / "request.json", max_bytes=256 * 1024)
    try:
        execute(root, document)
    except Exception as error:
        # Raw provider/network exceptions may carry signed URLs or credentials.
        write_record(root, "failure.json", {"schema_version": 1, "error_type": type(error).__name__,
                     "http_status": getattr(error, "status", None)})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
