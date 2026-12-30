"""Unified Hugging Face discovery and bounded model-download authority.

The behavior is adapted from TQ's tested Model Hub instead of creating a
second downloader.  AR keeps TQ's bounded queue, subprocess isolation,
resume, progress, cancellation, stale-part cleanup, and exact shutdown while
placing content directly in the single inference Hugging Face root used by
the local model fleet.
"""

from __future__ import annotations

import collections
import hashlib
import itertools
import json
import os
import queue
import re
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from .hugging_face_access import (
    HuggingFaceAccess,
    HuggingFaceRedirectHandler,
    hugging_face_headers,
)
from .operation_debug_log import OperationDebugLog
from .bounded_json import read_bounded_json
from .product_artifacts import ProductArtifactError, ProductArtifactReference, ProductArtifactStore
from .log_failure_note import note_failure


HF_API = "https://huggingface.co/api/models"
HF_BASE = "https://huggingface.co"
MODEL_HUB_SCHEMA_VERSION = 1
_UNPAGED_INVENTORY = object()
MAX_API_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_SEARCH_RESULTS = 50
MAX_REPOSITORY_FILES = 20_000
MAX_DOWNLOAD_FILES = 512
MAX_FILE_BYTES = 256 * 1024**3
MAX_STATUS_ENTRIES = 512
MAX_PLAN_ENTRIES = 128
PLAN_TTL_SECONDS = 30 * 60
COMPLETED_STATUS_TTL_SECONDS = 30 * 60
_REPOSITORY = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z")
_REVISION = re.compile(r"\A[0-9a-f]{40}\Z")
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_SAFE_SEGMENT = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._+@-]{0,254}\Z")
_ARCHITECTURE_LABEL = re.compile(r"\A[A-Za-z][A-Za-z0-9_.-]{0,127}\Z")
_SORTS = frozenset({"downloads", "likes", "createdAt", "lastModified", "trendingScore"})
_MODEL_TYPES = frozenset({"gguf", "safetensors", "gptq", "awq", "all"})


class ModelHubError(RuntimeError):
    """A bounded Model Hub request could not be completed."""


class ModelHubUnavailable(ModelHubError):
    """The remote Hub or local download authority is unavailable."""


class ModelHubConflict(ModelHubError):
    """The reviewed Hub state changed or the queue cannot admit more work."""


def _canonical(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _digest(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _repository(value: Any) -> str:
    if not isinstance(value, str) or _REPOSITORY.fullmatch(value) is None:
        raise ValueError("repository_id is invalid")
    return value


def _revision(value: Any) -> str:
    if not isinstance(value, str) or _REVISION.fullmatch(value) is None:
        raise ValueError("revision must be one exact 40-character commit SHA")
    return value


def hub_revision_ref(value: Any) -> str:
    """A bounded branch/tag/commit selector; download plans still pin a commit."""
    if (not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", value) is None
            or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise ValueError("Hugging Face revision selector is invalid")
    return value


def _filename(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 1024 or "\\" in value:
        raise ValueError("filename is invalid")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or any(
        part in {"", ".", ".."}
        or part.startswith(".")
        or _SAFE_SEGMENT.fullmatch(part) is None
        for part in path.parts
    ):
        raise ValueError("filename is not a safe repository-relative path")
    return path.as_posix()


def _bounded_integer(value: Any, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError as error:
            raise ValueError(f"{name} must be an integer") from error
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


class _PublicHuggingFaceRedirectHandler(HuggingFaceRedirectHandler):
    """Strip HF auth off huggingface.co and reject redirects to non-public/non-443 URLs."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        from .model_hub_download_worker import _public_https_url

        _public_https_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _public_hf_opener(token: str | None) -> urllib.request.OpenerDirector:
    from .model_hub_download_worker import _PublicHttpsHandler

    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _PublicHuggingFaceRedirectHandler(token),
        _PublicHttpsHandler(),
    )


def _read_json(url: str, *, token: str | None = None) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "AgentRocko/0.1 model-hub",
            **hugging_face_headers(url, token),
        },
        method="GET",
    )
    opener = _public_hf_opener(token)
    try:
        with opener.open(request, timeout=20.0) as response:
            payload = response.read(MAX_API_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        if error.code in {401, 403}:
            raise ModelHubUnavailable(
                "Check the saved token and model access on Hugging Face."
            ) from None
        raise ModelHubUnavailable("Hugging Face could not be reached") from None
    except (OSError, urllib.error.URLError, ValueError):
        raise ModelHubUnavailable("Hugging Face could not be reached") from None
    if len(payload) > MAX_API_RESPONSE_BYTES:
        raise ModelHubUnavailable("Hugging Face response exceeded its byte bound")
    try:
        return json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ModelHubUnavailable("Hugging Face returned invalid JSON") from None


def model_card(repository_id: str, revision: str, *, token: str | None = None) -> dict[str, Any]:
    """Read a bounded model card at the exact revision displayed by the browser."""
    repository_id = _repository(repository_id)
    revision = _revision(revision)
    url = f"{HF_BASE}/{quote(repository_id, safe='/')}/raw/{revision}/README.md"
    request = urllib.request.Request(url, headers={"Accept":"text/plain", "User-Agent":"AgentRocko/0.1 model-hub",
                                                 **hugging_face_headers(url,token)}, method="GET")
    opener = _public_hf_opener(token)
    found = True
    try:
        with opener.open(request, timeout=20.0) as response:
            payload = response.read(256 * 1024 + 1)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise ModelHubUnavailable("Model card could not be read. Check model access and the saved Hugging Face token.") from None
        payload = b""
        found = False
    except (OSError, urllib.error.URLError, ValueError):
        raise ModelHubUnavailable("Model card could not be reached") from None
    truncated = len(payload) > 256 * 1024
    # Replacement handles a multibyte character split at the preview boundary.
    content = payload[:256 * 1024].decode("utf-8", errors="replace")
    return {"schema_version":1, "repository_id":repository_id, "revision":revision,
            "found":found, "truncated":truncated, "content":content, "format":"markdown_text"}


def search_models(
    query: str,
    *,
    model_type: str = "gguf",
    sort: str = "downloads",
    limit: int = 20,
    token: str | None = None,
) -> dict[str, Any]:
    if not isinstance(query, str) or len(query) > 256 or any(ord(c) < 32 for c in query):
        raise ValueError("query must be bounded text")
    if model_type not in _MODEL_TYPES:
        raise ValueError("model_type is unsupported")
    if sort not in _SORTS:
        raise ValueError("sort is unsupported")
    limit = _bounded_integer(limit, "limit", 1, MAX_SEARCH_RESULTS)
    parameters = {"sort": sort, "direction": "-1", "limit": str(limit)}
    if query.strip():
        parameters["search"] = query.strip()
    if model_type == "gguf":
        parameters["filter"] = "gguf"
    elif model_type == "safetensors":
        parameters["filter"] = "safetensors"
    elif model_type in {"gptq", "awq"}:
        parameters["filter"] = model_type
    url = f"{HF_API}?{urlencode(parameters)}"
    value = _read_json(url) if token is None else _read_json(url, token=token)
    if not isinstance(value, list):
        raise ModelHubUnavailable("Hugging Face search returned an invalid result")
    models: list[dict[str, Any]] = []
    for raw in value[:limit]:
        if not isinstance(raw, Mapping):
            continue
        model_id = raw.get("id")
        if not isinstance(model_id, str) or _REPOSITORY.fullmatch(model_id) is None:
            continue
        revision = raw.get("sha")
        models.append(
            {
                "repository_id": model_id,
                "revision": revision if isinstance(revision, str) and _REVISION.fullmatch(revision) else None,
                "author": raw.get("author") if isinstance(raw.get("author"), str) else "",
                "downloads": raw.get("downloads") if isinstance(raw.get("downloads"), int) else 0,
                "likes": raw.get("likes") if isinstance(raw.get("likes"), int) else 0,
                "pipeline_tag": raw.get("pipeline_tag") if isinstance(raw.get("pipeline_tag"), str) else "",
                "gated": bool(raw.get("gated", False)),
                "last_modified": raw.get("lastModified") if isinstance(raw.get("lastModified"), str) else "",
                "tags": [tag for tag in raw.get("tags", [])[:64] if isinstance(tag, str) and len(tag) <= 128],
            }
        )
    return {
        "schema_version": MODEL_HUB_SCHEMA_VERSION,
        "query": query,
        "model_type": model_type,
        "sort": sort,
        "returned": len(models),
        "models": models,
        "source": "live_huggingface",
    }


def model_info(repository_id: str, *, token: str | None = None, revision_ref: str | None = None) -> dict[str, Any]:
    repository_id = _repository(repository_id)
    url = f"{HF_API}/{quote(repository_id, safe='/')}?blobs=true"
    if revision_ref is not None:
        revision_ref = hub_revision_ref(revision_ref)
        url = f"{HF_API}/{quote(repository_id, safe='/')}/revision/{quote(revision_ref, safe='')}?blobs=true"
    raw = _read_json(url) if token is None else _read_json(url, token=token)
    if not isinstance(raw, Mapping):
        raise ModelHubUnavailable("Hugging Face model information is invalid")
    revision = _revision(raw.get("sha"))
    if revision_ref is not None and _REVISION.fullmatch(revision_ref) and revision != revision_ref:
        raise ModelHubConflict("Hugging Face returned a different commit than requested")
    config = raw.get("config") if isinstance(raw.get("config"), Mapping) else {}
    gguf = raw.get("gguf") if isinstance(raw.get("gguf"), Mapping) else {}
    model_type = config.get("model_type")
    if not isinstance(model_type, str) or _ARCHITECTURE_LABEL.fullmatch(model_type) is None:
        model_type = None
    architectures = config.get("architectures")
    architecture = architectures[0] if isinstance(architectures, list) and architectures else None
    if not isinstance(architecture, str) or _ARCHITECTURE_LABEL.fullmatch(architecture) is None:
        architecture = None
    gguf_architecture = gguf.get("architecture")
    if not isinstance(gguf_architecture, str) or _ARCHITECTURE_LABEL.fullmatch(gguf_architecture) is None:
        gguf_architecture = None
    # Qwen3.5 declares separate dense and MoE model types. Other families stay
    # unknown rather than inferring their layout from a repository or filename.
    qwen_variants = {
        "qwen3_5": ("Qwen3_5ForConditionalGeneration", "dense"),
        "qwen3_5_moe": ("Qwen3_5MoeForConditionalGeneration", "mixture_of_experts"),
    }
    declared_class, variant = qwen_variants.get(model_type, (None, None))
    architecture_variant = variant if architecture in {None, declared_class} else None
    siblings = raw.get("siblings", [])
    if not isinstance(siblings, list) or len(siblings) > MAX_REPOSITORY_FILES:
        raise ModelHubUnavailable("Hugging Face repository file list is outside its bound")
    files: list[dict[str, Any]] = []
    for sibling in siblings:
        if not isinstance(sibling, Mapping):
            continue
        try:
            name = _filename(sibling.get("rfilename"))
        except ValueError:
            continue
        lfs = sibling.get("lfs") if isinstance(sibling.get("lfs"), Mapping) else {}
        size_value = lfs.get("size", sibling.get("size"))
        size = size_value if isinstance(size_value, int) and 0 <= size_value <= MAX_FILE_BYTES else None
        oid = lfs.get("sha256", lfs.get("oid"))
        if isinstance(oid, str) and oid.startswith("sha256:"):
            oid = oid.removeprefix("sha256:")
        sha256 = oid if isinstance(oid, str) and _SHA256.fullmatch(oid) else None
        lower = name.lower()
        files.append(
            {
                "filename": name,
                "size_bytes": size,
                "sha256": sha256,
                "kind": (
                    "gguf"
                    if lower.endswith(".gguf")
                    else "safetensors"
                    if lower.endswith(".safetensors")
                    else "metadata"
                ),
            }
        )
    files.sort(key=lambda item: item["filename"])
    return {
        "schema_version": MODEL_HUB_SCHEMA_VERSION,
        "repository_id": repository_id,
        "revision": revision,
        "gated": bool(raw.get("gated", False)),
        "private": bool(raw.get("private", False)),
        "downloads": raw.get("downloads") if isinstance(raw.get("downloads"), int) else 0,
        "likes": raw.get("likes") if isinstance(raw.get("likes"), int) else 0,
        "pipeline_tag": raw.get("pipeline_tag") if isinstance(raw.get("pipeline_tag"), str) else "",
        "model_type": model_type,
        "architecture": architecture,
        "gguf_architecture": gguf_architecture,
        "architecture_variant": architecture_variant,
        "file_count": len(files),
        "files": files,
        "source": "exact_huggingface_repository",
    }


class ModelHubDownloadManager:
    """Bounded TQ-derived download queue over AR's shared model cache."""

    def __init__(
        self,
        model_root: str | Path,
        *,
        operation_log: OperationDebugLog | None = None,
        worker_count: int | None = None,
        queue_max: int | None = None,
        hugging_face_access: HuggingFaceAccess | None = None,
        artifact_store: ProductArtifactStore | None = None,
    ) -> None:
        if hugging_face_access is not None and not isinstance(
            hugging_face_access, HuggingFaceAccess
        ):
            raise TypeError("hugging_face_access must be HuggingFaceAccess or null")
        self.hugging_face_access = hugging_face_access
        if artifact_store is not None and not isinstance(artifact_store, ProductArtifactStore):
            raise TypeError("artifact_store must be ProductArtifactStore or null")
        self.artifact_store = artifact_store
        self.model_root = Path(model_root).resolve(strict=False)
        if str(self.model_root) in {"/", "/var", "/var/cache"}:
            raise ValueError("model_root must be a bounded directory")
        self.model_root.mkdir(parents=True, exist_ok=True)
        if self.model_root.is_symlink() or not self.model_root.is_dir():
            raise ValueError("model_root must be a real directory")
        self.operation_log = operation_log
        self.worker_count = _bounded_integer(
            worker_count if worker_count is not None else int(os.environ.get("AR_MODEL_HUB_WORKERS", "2")),
            "worker_count",
            1,
            8,
        )
        self.queue_max = _bounded_integer(
            queue_max if queue_max is not None else int(os.environ.get("AR_MODEL_HUB_QUEUE_MAX", "64")),
            "queue_max",
            self.worker_count,
            512,
        )
        self._queue: queue.Queue[str | object] = queue.Queue(maxsize=self.queue_max)
        self._sentinel = object()
        self._lock = threading.RLock()
        self._submit_lock = threading.Lock()
        self._workers_started = False
        self._workers: list[threading.Thread] = []
        self._shutdown = False
        self._downloads: dict[str, dict[str, Any]] = {}
        self._processes: dict[str, subprocess.Popen[str]] = {}
        self._plans: collections.OrderedDict[str, tuple[float, dict[str, Any]]] = collections.OrderedDict()
        self._plan_urls: dict[str, str] = {}
        self.cleanup_stale_parts()

    def _emit(
        self,
        level: str,
        event_type: str,
        message: str,
        *,
        details: Mapping[str, Any],
        outcome: str | None = None,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        try:
            self.operation_log.emit(
                level=level,
                event_type=event_type,
                component="model.hub",
                message=message,
                details=details,
                outcome=outcome,
                durable=durable,
            )
        except Exception:
            return

    def _destination(self, repository_id: str, revision: str, filename: str) -> Path:
        owner, repository = repository_id.split("/", 1)
        repository_root = self.model_root / f"models--{owner}--{repository}"
        destination = repository_root / "snapshots" / revision / Path(*PurePosixPath(filename).parts)
        resolved_parent = destination.parent.resolve(strict=False)
        resolved_root = self.model_root.resolve(strict=True)
        if not resolved_parent.is_relative_to(resolved_root):
            raise ValueError("download destination escaped the shared model root")
        return destination

    def _download_url(self, repository_id: str, revision: str, filename: str) -> str:
        return (
            f"{HF_BASE}/{quote(repository_id, safe='/')}/resolve/"
            f"{quote(revision, safe='')}/{quote(filename, safe='/')}?download=true"
        )

    def review(
        self,
        repository_id: str,
        filenames: Sequence[str],
        *,
        snapshot: bool = False,
        revision_ref: str | None = None,
    ) -> dict[str, Any]:
        repository_id = _repository(repository_id)
        if isinstance(filenames, (str, bytes, bytearray)) or not isinstance(filenames, Sequence):
            raise ValueError("filenames must be an array")
        selected_names = tuple(dict.fromkeys(_filename(item) for item in filenames))
        if not 1 <= len(selected_names) <= MAX_DOWNLOAD_FILES:
            raise ValueError(f"filenames must contain 1..{MAX_DOWNLOAD_FILES} unique files")
        token = self.hugging_face_access.token() if self.hugging_face_access is not None else None
        info_options = {}
        if token is not None:
            info_options["token"] = token
        if revision_ref is not None:
            info_options["revision_ref"] = hub_revision_ref(revision_ref)
        info = model_info(repository_id, **info_options)
        available = {item["filename"]: item for item in info["files"]}
        missing = [name for name in selected_names if name not in available]
        if missing:
            raise ModelHubConflict(f"reviewed repository no longer contains {missing[0]}")
        selected: list[dict[str, Any]] = []
        total = 0
        unknown_sizes = 0
        for name in sorted(selected_names):
            source = available[name]
            size = source["size_bytes"]
            if size is None:
                unknown_sizes += 1
            else:
                total += size
            selected.append(
                {
                    "filename": name,
                    "size_bytes": size,
                    "sha256": source["sha256"],
                    "kind": source["kind"],
                }
            )
        body = {
            "schema_version": MODEL_HUB_SCHEMA_VERSION,
            "plan_kind": "huggingface_snapshot" if snapshot else "huggingface_files",
            "repository_id": repository_id,
            "revision": info["revision"],
            "files": selected,
            "file_count": len(selected),
            "known_total_bytes": total,
            "unknown_size_count": unknown_sizes,
            "single_copy_shared_cache": True,
            "automatic_load": False,
            "automatic_engine_install": False,
        }
        plan = {**body, "plan_sha256": _digest(body)}
        with self._lock:
            self._expire_locked()
            self._plans[plan["plan_sha256"]] = (time.monotonic(), plan)
            self._plans.move_to_end(plan["plan_sha256"])
            while len(self._plans) > MAX_PLAN_ENTRIES:
                key, _record = self._plans.popitem(last=False)
                self._plan_urls.pop(key, None)
        self._emit(
            "INFO",
            "model.hub.download.reviewed",
            "Reviewed an exact Hugging Face download without starting network transfer.",
            details={
                "repository_id": repository_id,
                "revision": info["revision"],
                "file_count": len(selected),
                "known_total_bytes": total,
                "plan_sha256": plan["plan_sha256"],
            },
            outcome="reviewed",
        )
        return plan

    def review_url(self, url: str, filename: str, *, maximum_bytes: int,
                   sha256: str | None = None, timeout_seconds: int = 3600) -> dict[str, Any]:
        from .model_hub_download_worker import DownloadRejected, validate_download_url

        if self.artifact_store is None:
            raise ModelHubUnavailable("Managed artifact storage is unavailable")
        try:
            validate_download_url(url)
        except DownloadRejected as error:
            raise ValueError(str(error)) from None
        filename = _filename(filename)
        if "/" in filename:
            raise ValueError("direct download filename must be a single name")
        maximum_bytes = _bounded_integer(maximum_bytes, "maximum_bytes", 1,
                                         min(MAX_FILE_BYTES, self.artifact_store.max_artifact_bytes))
        timeout_seconds = _bounded_integer(timeout_seconds, "timeout_seconds", 1, 86400)
        if sha256 is not None and (not isinstance(sha256, str) or not _SHA256.fullmatch(sha256)):
            raise ValueError("sha256 must be an exact lowercase SHA-256 or null")
        parsed = urlsplit(url)
        body = {
            "schema_version": 1, "plan_kind": "direct_url", "repository_id": None, "revision": None,
            "source_origin": "https://" + parsed.netloc.lower().removesuffix(":443"),
            "source_sha256": hashlib.sha256(url.encode("utf-8")).hexdigest(),
            "files": [{"filename": filename, "size_bytes": None, "sha256": sha256,
                       "kind": "gguf" if filename.lower().endswith(".gguf") else "safetensors" if filename.lower().endswith(".safetensors") else "file"}],
            "file_count": 1, "known_total_bytes": 0, "unknown_size_count": 1,
            "maximum_bytes": maximum_bytes, "maximum_disk_bytes": maximum_bytes * 2,
            "timeout_seconds": timeout_seconds, "single_copy_shared_cache": True,
            "automatic_load": False, "automatic_engine_install": False,
        }
        plan = {**body, "plan_sha256": _digest(body)}
        with self._lock:
            self._expire_locked()
            self._plans[plan["plan_sha256"]] = (time.monotonic(), plan)
            self._plan_urls[plan["plan_sha256"]] = url
            self._plans.move_to_end(plan["plan_sha256"])
            while len(self._plans) > MAX_PLAN_ENTRIES:
                key, _record = self._plans.popitem(last=False)
                self._plan_urls.pop(key, None)
        return plan

    def _plan_destination(self, plan, file_plan):
        if plan["plan_kind"] != "direct_url":
            return self._destination(plan["repository_id"], plan["revision"], file_plan["filename"])
        destination = self.model_root / "direct" / plan["plan_sha256"] / "transfer.bin"
        if destination.parent.resolve(strict=False) != destination.parent:
            raise ModelHubConflict("Managed download staging cannot contain links")
        for candidate in (destination, destination.with_name("transfer.bin.part")):
            if candidate.is_symlink() or (candidate.exists() and not stat.S_ISREG(candidate.lstat().st_mode)):
                raise ModelHubConflict("Managed download staging must contain regular files")
        return destination

    def _expire_locked(self) -> None:
        now = time.monotonic()
        for key, (created, _plan) in tuple(self._plans.items()):
            if now - created > PLAN_TTL_SECONDS:
                self._plans.pop(key, None)
                self._plan_urls.pop(key, None)
        wall = time.time()
        for key, entry in tuple(self._downloads.items()):
            finished = entry.get("finished_at")
            if entry.get("status") in {"complete", "error", "cancelled"} and isinstance(finished, float) and wall - finished > COMPLETED_STATUS_TTL_SECONDS:
                self._downloads.pop(key, None)

    def _ensure_workers(self) -> None:
        with self._lock:
            if self._shutdown:
                raise ModelHubConflict("download manager is shutting down")
            if self._workers_started:
                return
            for index in range(self.worker_count):
                worker = threading.Thread(
                    target=self._worker_loop,
                    name=f"model-hub-worker-{index}",
                    daemon=True,
                )
                worker.start()
                self._workers.append(worker)
            self._workers_started = True
        self._emit(
            "INFO",
            "model.hub.workers.started",
            "Started the bounded Model Hub worker pool.",
            details={"workers": self.worker_count, "queue_max": self.queue_max},
            outcome="succeeded",
        )

    def start(self, plan_sha256: str, *, confirmed: bool) -> dict[str, Any]:
        if not isinstance(plan_sha256, str) or _SHA256.fullmatch(plan_sha256) is None:
            raise ValueError("reviewed_plan_sha256 is invalid")
        if confirmed is not True:
            raise ValueError("confirmed must be true")
        with self._submit_lock:
            with self._lock:
                self._expire_locked()
                record = self._plans.get(plan_sha256)
                if record is None:
                    raise ModelHubConflict("download plan is absent or expired; review it again")
                plan = record[1]
                if _digest({key: value for key, value in plan.items() if key != "plan_sha256"}) != plan_sha256:
                    raise ModelHubConflict("download plan digest changed")
                if self._shutdown:
                    raise ModelHubConflict("download manager is shutting down")
                if self._queue.qsize() + len(plan["files"]) > self.queue_max:
                    raise ModelHubConflict("bounded model download queue is full")
                destinations = [self._plan_destination(plan, file) for file in plan["files"]]
                if any(entry["status"] in {"queued", "downloading"} and entry["destination"] in destinations
                       for entry in self._downloads.values()):
                    raise ModelHubConflict("That file is already queued or downloading")
                if len(self._downloads) + len(plan["files"]) > MAX_STATUS_ENTRIES:
                    for key, entry in tuple(self._downloads.items()):
                        if len(self._downloads) + len(plan["files"]) <= MAX_STATUS_ENTRIES:
                            break
                        if entry["status"] not in {"queued", "downloading"}:
                            self._downloads.pop(key)
                    if len(self._downloads) + len(plan["files"]) > MAX_STATUS_ENTRIES:
                        raise ModelHubConflict("Model download status capacity is full")
            self._ensure_workers()
            batch_id = f"hub-batch-{uuid.uuid4().hex}"
            created: list[dict[str, Any]] = []
            for file_plan in plan["files"]:
                download_id = f"hub-{uuid.uuid4().hex}"
                destination = self._plan_destination(plan, file_plan)
                entry = {
                    "download_id": download_id,
                    "batch_id": batch_id,
                    "status": "queued",
                    "repository_id": plan["repository_id"],
                    "revision": plan["revision"],
                    "filename": file_plan["filename"],
                    "kind": file_plan["kind"],
                    "expected_size": file_plan["size_bytes"],
                    "expected_sha256": file_plan["sha256"],
                    "bytes_downloaded": 0,
                    "sha256": None,
                    "binding": None,
                    "error": None,
                    "last_log": None,
                    "log": collections.deque(maxlen=24),
                    "created_at": time.time(),
                    "started_at": None,
                    "finished_at": None,
                    "destination": destination,
                    "snapshot_plan": plan["plan_kind"] == "huggingface_snapshot",
                    "source_kind": "direct_url" if plan["plan_kind"] == "direct_url" else "huggingface",
                    "source_origin": plan.get("source_origin", HF_BASE),
                    "source_url": self._plan_urls.get(plan_sha256),
                    "maximum_bytes": plan.get("maximum_bytes", MAX_FILE_BYTES),
                    "timeout_seconds": plan.get("timeout_seconds", 86400),
                }
                with self._lock:
                    self._downloads[download_id] = entry
                self._queue.put_nowait(download_id)
                created.append(self._public_entry(entry))
            with self._lock:
                self._plans.pop(plan_sha256, None)
                self._plan_urls.pop(plan_sha256, None)
        self._emit(
            "INFO",
            "model.hub.download.queued",
            "Queued a reviewed Hugging Face model download batch.",
            details={
                "batch_id": batch_id,
                "repository_id": plan["repository_id"],
                "revision": plan["revision"],
                "file_count": len(created),
                "known_total_bytes": plan["known_total_bytes"],
                "plan_sha256": plan_sha256,
            },
            outcome="queued",
            durable=True,
        )
        return {
            "schema_version": MODEL_HUB_SCHEMA_VERSION,
            "batch_id": batch_id,
            "downloads": created,
            "queued": len(created),
            "automatic_load": False,
            "automatic_engine_install": False,
        }

    def _worker_loop(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is self._sentinel:
                    return
                assert isinstance(item, str)
                self._execute(item)
            except Exception as error:
                with self._lock:
                    current = self._downloads.get(item) if isinstance(item, str) else None
                    if current is not None and current["status"] not in {
                        "complete", "error", "cancelled"
                    }:
                        current["status"] = "cancelled" if self._shutdown else "error"
                        if current["status"] == "error":
                            current["error"] = "Model download failed."
                        current["finished_at"] = time.time()
                self._emit(
                    "ERROR",
                    "model.hub.worker.failed",
                    "A bounded Model Hub worker task failed.",
                    details={"error_type": type(error).__name__},
                    outcome="failed",
                    durable=True,
                )
            finally:
                with self._lock:
                    if isinstance(item, str):
                        current = self._downloads.get(item)
                        if current is not None:
                            current["source_url"] = None
                        process = self._processes.get(item)
                        if process is not None and process.poll() is not None:
                            self._processes.pop(item, None)
                self._queue.task_done()

    def _execute(self, download_id: str) -> None:
        with self._lock:
            entry = self._downloads.get(download_id)
            if entry is None or entry["status"] == "cancelled" or self._shutdown:
                return
            entry["status"] = "downloading"
            entry["started_at"] = time.time()
            destination = entry["destination"]
            direct = entry["source_kind"] == "direct_url"
            command = [
                sys.executable,
                "-m",
                "agent_rocko.model_hub_download_worker",
                "file",
                "-" if direct else self._download_url(entry["repository_id"], entry["revision"], entry["filename"]),
                str(destination),
                str(entry["maximum_bytes"]),
                "-" if entry["expected_size"] is None else str(entry["expected_size"]),
                "-" if entry["expected_sha256"] is None else entry["expected_sha256"],
            ]
        token = (
            self.hugging_face_access.token()
            if self.hugging_face_access is not None and
            (not direct or urlsplit(entry["source_url"]).hostname == "huggingface.co") else None
        )
        credential_input = None
        if direct:
            credential_input = json.dumps({"url": entry["source_url"], "token": token,
                                           "timeout_seconds": entry["timeout_seconds"]}, separators=(",", ":"))
            command.append("--request-stdin")
        elif token is not None:
            credential_input = json.dumps({"token": token}, separators=(",", ":"))
            if len(credential_input.encode("utf-8")) > 1024:
                raise ValueError("Credential input exceeds its bound.")
            command.append("--credential-stdin")
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE if credential_input is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        with self._lock:
            self._processes[download_id] = process
            current = self._downloads.get(download_id)
            if current is None or current["status"] == "cancelled" or self._shutdown:
                process.terminate()
        if credential_input is not None:
            try:
                assert process.stdin is not None
                try:
                    process.stdin.write(credential_input)
                    process.stdin.flush()
                finally:
                    process.stdin.close()
            except BrokenPipeError:
                pass
            except BaseException:
                try:
                    if process.poll() is None:
                        process.kill()
                finally:
                    process.wait()
                    if process.stdout is not None:
                        process.stdout.close()
                    with self._lock:
                        self._processes.pop(download_id, None)
                raise
        complete: dict[str, Any] | None = None
        assert process.stdout is not None
        for raw_line in process.stdout:
            if token is not None:
                raw_line = raw_line.replace(token, "[redacted]")
            line = raw_line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                event = {"event": "log", "message": line[:1000]}
            with self._lock:
                current = self._downloads.get(download_id)
                if current is None:
                    continue
                current["log"].append(event)
                current["last_log"] = event
                if event.get("event") == "progress" and isinstance(event.get("bytes_downloaded"), int):
                    current["bytes_downloaded"] = event["bytes_downloaded"]
                if event.get("event") == "complete":
                    complete = event
        return_code = process.wait()
        process.stdout.close()
        binding = None
        imported_ref_id: str | None = None
        if direct and return_code == 0 and complete is not None:
            sha = complete.get("sha256")
            candidate_ref_id = f"model-hub/{sha}" if isinstance(sha, str) and _SHA256.fullmatch(sha) else None
            get_ref = getattr(self.artifact_store, "get_reference", None) if self.artifact_store is not None else None
            had_ref_before = (
                candidate_ref_id is not None
                and callable(get_ref)
                and get_ref(candidate_ref_id) is not None
            )
            try:
                binding = self._import_direct(entry, complete)
            except BaseException:
                # Staging is published nowhere else; never strand a full file.
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            if candidate_ref_id is not None and not had_ref_before:
                imported_ref_id = candidate_ref_id
        cleanup_cancelled_direct = False
        public = None
        with self._lock:
            self._processes.pop(download_id, None)
            current = self._downloads.get(download_id)
            if current is None:
                cleanup_cancelled_direct = direct
            elif current["status"] == "cancelled" or self._shutdown:
                current["status"] = "cancelled"
                if direct:
                    cleanup_cancelled_direct = True
                current["finished_at"] = time.time()
                public = self._public_entry(current)
            elif return_code == 0 and complete is not None:
                current["bytes_downloaded"] = complete["bytes_downloaded"]
                current["sha256"] = complete["sha256"]
                current["binding"] = binding or {
                    "kind": "huggingface_file",
                    "repository_id": current["repository_id"],
                    "revision": current["revision"],
                    "filename": current["filename"],
                    "sha256": current["sha256"],
                }
                self._write_file_receipt(current)
                current["status"] = "complete"
                if direct:
                    try:
                        destination.unlink(missing_ok=True)
                    except OSError:
                        current["last_log"] = {"event": "cleanup_pending", "message": "Verified artifact retained; staging file cleanup could not finish."}
                current["finished_at"] = time.time()
                public = self._public_entry(current)
            else:
                current["status"] = "error"
                current["error"] = "Download failed; inspect the bounded log tail."
                last = current.get("last_log") or {}
                if last.get("event") == "error" and last.get("error_type") == "NotEnoughDiskSpace":
                    current["error"] = str(last.get("message") or "")[:1000]  # storage1: say what is needed
                current["finished_at"] = time.time()
                public = self._public_entry(current)
        if cleanup_cancelled_direct:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            remove_ref = (
                getattr(self.artifact_store, "remove_reference", None)
                if self.artifact_store is not None
                else None
            )
            artifact_id = binding.get("artifact_id") if isinstance(binding, Mapping) else None
            if imported_ref_id is not None and isinstance(artifact_id, str) and callable(remove_ref):
                try:
                    remove_ref(imported_ref_id, expected_artifact_id=artifact_id)
                except Exception:
                    pass
        if public is None:
            return
        self._emit(
            "INFO" if public["status"] == "complete" else "ERROR",
            "model.hub.download.finished",
            "A Hugging Face model file download reached terminal state.",
            details=public,
            outcome=public["status"],
            durable=True,
        )

    def _import_direct(self, entry, complete):
        def cancelled():
            with self._lock:
                return self._shutdown or entry["status"] == "cancelled"
        if cancelled():
            raise InterruptedError("Download import cancelled")
        if not 1 <= complete["bytes_downloaded"] <= entry["maximum_bytes"]:
            raise ValueError("Downloaded file exceeded its reviewed size bound")
        if entry["kind"] == "gguf":
            with entry["destination"].open("rb") as stream:
                if stream.read(4) != b"GGUF":
                    raise ValueError("Downloaded file does not contain GGUF data")
        manifest = self.artifact_store.put_file(
            entry["destination"], media_type="application/octet-stream", producer="model-hub",
            metadata={"filename": entry["filename"], "source_origin": entry["source_origin"]},
            expected_size_bytes=complete["bytes_downloaded"], expected_sha256=complete["sha256"],
            cancel_check=cancelled,
        )
        self.artifact_store.add_reference(ProductArtifactReference(
            reference_id=f"model-hub/{manifest.sha256}", artifact_id=manifest.artifact_id,
            owner_kind="system", owner_id="model-hub", purpose="downloaded-model",
            created_at_ns=manifest.created_at_ns, retain_until_ns=None,
        ))
        return {"kind": "product_artifact", "artifact_id": manifest.artifact_id}

    def _write_file_receipt(self, entry: Mapping[str, Any]) -> None:
        destination = Path(entry["destination"])
        receipt = destination.with_name(destination.name + ".agent-rocko-model.json")
        body = {
            "schema_version": MODEL_HUB_SCHEMA_VERSION,
            "repository_id": entry["repository_id"],
            "revision": entry["revision"],
            "filename": entry["filename"],
            "size_bytes": entry["bytes_downloaded"],
            "sha256": entry["sha256"],
            "binding": entry["binding"],
            "completed_at_ns": time.time_ns(),
            "single_copy_shared_cache": True,
        }
        if entry.get("source_kind") == "direct_url":
            body.update(source_kind="direct_url", source_origin=entry["source_origin"], kind=entry["kind"])
        temporary = receipt.with_name(receipt.name + ".tmp")
        try:
            with temporary.open("wb") as handle:
                handle.write(_canonical(body) + b"\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, receipt)
        except BaseException:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _public_entry(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        log_tail = list(entry.get("log", ()))
        return {
            "download_id": entry["download_id"],
            "batch_id": entry["batch_id"],
            "status": entry["status"],
            "repository_id": entry["repository_id"],
            "revision": entry["revision"],
            "filename": entry["filename"],
            "kind": entry["kind"],
            "expected_size": entry["expected_size"],
            "bytes_downloaded": entry["bytes_downloaded"],
            "sha256": entry["sha256"],
            "binding": entry["binding"],
            "error": entry["error"],
            "last_log": entry["last_log"],
            "log_tail": log_tail[-8:],
            "created_at": entry["created_at"],
            "started_at": entry["started_at"],
            "finished_at": entry["finished_at"],
            "private_path_exposed": False,
            "source_kind": entry.get("source_kind", "huggingface"),
            "source_origin": entry.get("source_origin", HF_BASE),
        }

    def downloads(self) -> dict[str, Any]:
        with self._lock:
            self._expire_locked()
            entries = [self._public_entry(entry) for entry in self._downloads.values()]
            entries.sort(key=lambda item: (item["created_at"], item["download_id"]), reverse=True)
            entries = entries[:MAX_STATUS_ENTRIES]
            active = sum(item["status"] in {"queued", "downloading"} for item in entries)
            return {
                "schema_version": MODEL_HUB_SCHEMA_VERSION,
                "downloads": entries,
                "returned": len(entries),
                "active": active,
                "queue_depth": self._queue.qsize(),
                "queue_max": self.queue_max,
                "worker_count": self.worker_count,
                "single_copy_shared_cache": True,
            }

    def inventory(self, *, limit: Any = _UNPAGED_INVENTORY, repository_id: str | None = None,
                  cursor: Any = _UNPAGED_INVENTORY) -> dict[str, Any]:
        """Legacy file list, or explicit cursor pages scoped to one repository.

        Cursors are positions, never file paths or authority. An initial
        cursor=None opts into paging; omitting cursor keeps the legacy shape.
        """
        paged = cursor is not _UNPAGED_INVENTORY
        if limit is _UNPAGED_INVENTORY:
            limit = 16 if paged else 200
        limit = _bounded_integer(limit, "limit", 1, 512)
        repository_id = _repository(repository_id) if repository_id is not None else None
        after = None
        if paged and cursor is not None:
            if (not isinstance(cursor, Mapping) or set(cursor) != {"repository_id", "after"}
                    or cursor["repository_id"] != repository_id):
                raise ValueError("Inventory cursor differs from its repository filter")
            key = cursor["after"]
            if (not isinstance(key, (list, tuple)) or len(key) != 4 or any(not isinstance(v, str) for v in key)):
                raise ValueError("Inventory cursor position is invalid")
            if key[0]: _repository(key[0])
            if key[1]: _revision(key[1])
            _filename(key[2])
            if _SHA256.fullmatch(key[3]) is None:
                raise ValueError("Inventory cursor receipt identity is invalid")
            if repository_id is not None and key[0] != repository_id:
                raise ValueError("Inventory cursor differs from its repository filter")
            after = tuple(key)
        entries: list[dict[str, Any]] = []
        positions: dict[int, str] = {}
        def append_entry(item, receipt):
            if item.get("source_kind") == "direct_url":
                item["receipt_id"] = receipt.parent.name
            if paged:
                # Distinct direct downloads may share filename AND content.
                # Hash only the portable relative receipt identity, never its URL.
                positions[id(item)] = hashlib.sha256(
                    receipt.relative_to(self.model_root).as_posix().encode("utf-8")).hexdigest()
            entries.append(item)
        pending_removals = []
        scanned = 0
        # A repository filter avoids reading every unrelated receipt on disk.
        receipts = (self.model_root.glob("models--" + repository_id.replace("/", "--")
                    + "/snapshots/*/**/*.agent-rocko-model.json") if repository_id is not None else
                    itertools.chain(self.model_root.glob("direct/*/transfer.bin.agent-rocko-model.json"),
                        self.model_root.glob("models--*--*/snapshots/*/**/*.agent-rocko-model.json")))
        for receipt in receipts:
            scanned += 1
            if scanned > 20_000:
                break
            try:
                raw = read_bounded_json(receipt, max_bytes=16_384)
                if not isinstance(raw, Mapping):
                    continue
                if repository_id is not None and raw.get("repository_id") != repository_id:
                    continue
                binding = raw.get("binding")
                if not isinstance(binding, Mapping):
                    continue
                if raw.get("removal_pending"):
                    from .model_hub_removal_storage import finish_pending
                    pending = {"filename": raw.get("filename"), "status": "removal being finished"}
                    with self._lock:
                        current = read_bounded_json(receipt, max_bytes=16_384)
                        if current.get("removal_pending"):
                            try:
                                current = finish_pending(self, receipt, current, pending)
                            except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                                pending["error"] = str(exc)
                                current = None
                            if current is None or pending.get("error"):
                                pending_removals.append(pending)
                            if current is None:
                                continue
                        raw = current
                        binding = raw["binding"]
                if raw.get("source_kind") == "direct_url":
                    if self.artifact_store is None or binding.get("kind") != "product_artifact":
                        continue
                    manifest = self.artifact_store.get(binding["artifact_id"])
                    if manifest is None or manifest.sha256 != raw["sha256"] or manifest.size_bytes != raw["size_bytes"]:
                        continue
                    append_entry({key: raw[key] for key in ("repository_id", "revision", "filename", "size_bytes", "sha256", "binding", "single_copy_shared_cache", "source_kind", "source_origin", "kind")}, receipt)
                    continue
                destination = receipt.with_name(receipt.name.removesuffix(".agent-rocko-model.json"))
                if not destination.is_file() or destination.stat().st_size != raw.get("size_bytes"):
                    continue
                append_entry(
                    {
                        "repository_id": raw["repository_id"],
                        "revision": raw["revision"],
                        "filename": raw["filename"],
                        "size_bytes": raw["size_bytes"],
                        "sha256": raw["sha256"],
                        "binding": dict(binding),
                        "single_copy_shared_cache": True,
                    }, receipt
                )
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as noted:
                if not isinstance(noted, FileNotFoundError):  # A receipt deleted since the listing is not a failure.
                    note_failure("model_hub.download_receipt_failed",
                                 "A saved download receipt could not be read or checked; "
                                 "that downloaded model was left out of the list.",
                                 component="model_hub", error=noted, code="download_receipt_unusable",
                                 correlation={"receipt": "h-" + hashlib.sha256(str(receipt).encode("utf-8", "replace")).hexdigest()[:16]})
                continue
        def position(item):
            key = (item["repository_id"] or "", item["revision"] or "", item["filename"])
            return key + (positions[id(item)],) if paged else key
        entries.sort(key=position)
        if after is not None:
            entries = [item for item in entries if position(item) > after]
        selected = entries[:limit]
        result = {
            "schema_version": MODEL_HUB_SCHEMA_VERSION,
            "models": selected,
            "returned": len(selected),
            "has_more": len(entries) > limit or scanned > 20_000,
            "single_copy_shared_cache": True,
        }
        if pending_removals:
            result["pending_removals"] = pending_removals
        if paged:
            result.update(next_cursor=({"repository_id": repository_id, "after": list(position(selected[-1]))}
                if selected and len(entries) > limit else None), incomplete=scanned > 20_000)
        return result

    def resolve_downloaded_file(self, binding: Mapping[str, Any], *, verify: bool = True,
                                check_active=lambda: None) -> Path:
        """Resolve an exact completed Hub download without a network request.

        Reviews validate its completion receipt. Publication also hashes the file
        once, with cancellation/deadline checks between bounded reads.
        """
        if isinstance(binding, Mapping) and binding.get('kind') == 'product_artifact':
            if (set(binding) != {'kind', 'artifact_id', 'filename', 'sha256'} or self.artifact_store is None
                    or not isinstance(binding['sha256'], str) or not _SHA256.fullmatch(binding['sha256'])
                    or binding['artifact_id'] != 'sha256:'+binding['sha256']):
                raise ValueError('An exact downloaded artifact binding is required')
            if _filename(binding['filename']) != binding['filename']:
                raise ValueError('Model binding filename is not canonical')
            check_active()
            manifest = self.artifact_store.get(binding['artifact_id'])
            reference = self.artifact_store.get_reference('model-hub/'+binding['sha256'])
            if (manifest is None or reference is None or reference.artifact_id != binding['artifact_id']
                    or manifest.sha256 != binding['sha256'] or reference.owner_kind != 'system'
                    or reference.owner_id != 'model-hub' or reference.purpose != 'downloaded-model'
                    or not 0 < manifest.size_bytes <= MAX_FILE_BYTES):
                raise ModelHubConflict('The model download no longer owns this artifact')
            if verify:
                def cancelled():
                    check_active()
                    return False
                try:
                    _, path = self.artifact_store.resolve_verified_path(binding['artifact_id'], cancel_check=cancelled)
                except ProductArtifactError as exc:
                    raise ModelHubConflict('Downloaded model failed artifact verification') from exc
            else:
                path = self.artifact_store.root / manifest.relative_path
                if (path.resolve() != path.absolute() or not path.is_relative_to(self.artifact_store.root)
                        or not path.is_file() or path.stat().st_size != manifest.size_bytes):
                    raise ModelHubConflict('Downloaded artifact storage differs from its receipt')
            check_active()
            return path
        if not isinstance(binding, Mapping) or set(binding) != {
            "kind", "repository_id", "revision", "filename", "sha256",
        } or binding.get("kind") != "huggingface_file":
            raise ValueError("An exact Hugging Face file binding is required")
        repository = _repository(binding["repository_id"])
        revision = _revision(binding["revision"])
        filename = _filename(binding["filename"])
        if filename != binding["filename"] or not isinstance(binding["sha256"], str) or not _SHA256.fullmatch(binding["sha256"]):
            raise ValueError("Model binding filename or SHA-256 is invalid")
        check_active()
        path = self._destination(repository, revision, filename)
        try:
            if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
                raise ModelHubConflict("Downloaded model must be a regular file in the shared cache")
            before = path.stat()
            if not 0 <= before.st_size <= MAX_FILE_BYTES:
                raise ModelHubConflict("Downloaded model size is invalid")
            receipt = read_bounded_json(path.with_name(path.name + ".agent-rocko-model.json"), max_bytes=16_384)
            if (not isinstance(receipt, Mapping) or receipt.get("binding") != dict(binding)
                    or receipt.get("size_bytes") != before.st_size
                    or any(receipt.get(key) != binding[key] for key in ("repository_id", "revision", "filename", "sha256"))):
                raise ModelHubConflict("Model download receipt does not match the selected file")
            if verify:
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                        check_active()
                        digest.update(chunk)
                after = path.stat()
                fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
                if any(getattr(before, key) != getattr(after, key) for key in fields) or digest.hexdigest() != binding["sha256"]:
                    raise ModelHubConflict("Downloaded model failed exact SHA-256 verification")
            check_active()
            return path
        except InterruptedError:
            raise
        except OSError as exc:
            raise ModelHubUnavailable("Selected model file or completion receipt is unavailable") from exc

    def check_removal_download_idle(self, binding, destination):
        direct = binding["kind"] == "product_artifact"
        for key, row in self._downloads.items():
            if row["status"] not in {"queued", "downloading"} and key not in self._processes:
                continue
            same_artifact = (direct and row.get("source_kind") == "direct_url"
                             and row.get("expected_sha256") in (None, binding["artifact_id"][7:]))
            if row["destination"] == destination or same_artifact:
                raise ModelHubConflict(f"Stop download {key} ({row['filename']}) before removing this model.")

    def removal_target(self, binding, receipt_id=None):
        """Called under the submission and download locks. Only a hub receipt grants removal."""
        if not isinstance(binding, Mapping):
            raise ValueError("Choose an exact downloaded model binding")
        direct = binding.get("kind") == "product_artifact"
        if direct:
            if (set(binding) != {"kind", "artifact_id"} or not isinstance(binding["artifact_id"], str)
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", binding["artifact_id"])):
                raise ValueError("Choose an exact downloaded artifact binding")
            if not isinstance(receipt_id, str) or not _SHA256.fullmatch(receipt_id):
                raise ValueError("Choose the direct download's receipt_id from inventory")
            destination = self.model_root / "direct" / receipt_id / "transfer.bin"
        else:
            if binding.get("kind") != "huggingface_file" or receipt_id is not None:
                raise ValueError("Choose a downloaded Hub file")
            destination = self._destination(_repository(binding.get("repository_id")),
                _revision(binding.get("revision")), _filename(binding.get("filename")))
        self.check_removal_download_idle(binding, destination)
        receipt = destination.with_name(destination.name + ".agent-rocko-model.json")
        if receipt.resolve() != receipt or not receipt.is_file():
            raise ModelHubConflict("This download receipt is unavailable. Refresh the model list.")
        raw = read_bounded_json(receipt, max_bytes=16_384)
        if raw.get("binding") != binding or (raw.get("source_kind") == "direct_url") != direct:
            raise ModelHubConflict("The selected download receipt changed. Review removal again.")
        if raw.get("removal_pending"):
            from .model_hub_removal_storage import finish_pending
            status = {}
            raw = finish_pending(self, receipt, raw, status)
            if raw is None:
                leftover = status.get("artifact_leftover")
                if leftover:
                    raise ModelHubConflict(f"Artifact cleanup remains at {leftover['path']} ({leftover['size_bytes']} bytes).")
                raise ModelHubConflict("This file was already removed. Review the remaining download again.")
        source = dict(binding)
        aliases = []
        if direct:
            source.update(filename=raw["filename"], sha256=raw["sha256"])
            if destination.exists() or destination.is_symlink():
                raise ModelHubConflict("The direct download still has a transfer file. Finish its cleanup first.")
            for index, other in enumerate(self.model_root.glob("direct/*/transfer.bin.agent-rocko-model.json")):
                if index >= 20_000 or other.resolve() != other:
                    raise ModelHubConflict("Cannot verify all direct download receipts.")
                if other != receipt and read_bounded_json(other, max_bytes=16_384).get("binding") == binding:
                    aliases.append(other.parent.name)
        try:
            path = self.resolve_downloaded_file(source, verify=False)
            if raw["size_bytes"] != path.stat().st_size:
                raise ValueError("size differs")
        except (OSError, ValueError, ModelHubError) as exc:
            raise ModelHubConflict("The file on disk is not the downloaded one. Review removal again.") from exc
        return raw, path, receipt, aliases

    def cancel(self, download_id: str) -> dict[str, Any]:
        if not isinstance(download_id, str) or not download_id.startswith("hub-") or len(download_id) > 80:
            raise ValueError("download_id is invalid")
        with self._lock:
            entry = self._downloads.get(download_id)
            if entry is None:
                raise ModelHubConflict("download does not exist")
            if entry["status"] in {"complete", "error", "cancelled"}:
                return self._public_entry(entry)
            entry["status"] = "cancelled"
            entry["finished_at"] = time.time()
            process = self._processes.get(download_id)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3.0)
        with self._lock:
            result = self._public_entry(entry)
        self._emit(
            "INFO",
            "model.hub.download.cancelled",
            "Cancelled one exact Model Hub download.",
            details=result,
            outcome="cancelled",
            durable=True,
        )
        return result

    def cleanup_stale_parts(self, *, maximum_age_seconds: int = 30 * 24 * 60 * 60) -> dict[str, Any]:
        now = time.time()
        removed = 0
        reclaimed = 0
        scanned = 0
        for part in itertools.chain(self.model_root.glob("models--*--*/snapshots/**/*.part"),
                                    self.model_root.glob("direct/*/transfer.bin.part")):
            scanned += 1
            if scanned > 2048:
                break
            try:
                stat = part.stat()
                if now - stat.st_mtime < maximum_age_seconds:
                    continue
                reclaimed += stat.st_size
                part.unlink()
                removed += 1
            except OSError:
                continue
        if removed:
            self._emit(
                "INFO",
                "model.hub.parts.cleaned",
                "Removed stale incomplete Model Hub transfer files.",
                details={"removed": removed, "reclaimed_bytes": reclaimed, "scanned": scanned},
                outcome="succeeded",
                durable=True,
            )
        return {"removed": removed, "reclaimed_bytes": reclaimed, "scanned": scanned}

    def shutdown(self) -> dict[str, Any]:
        with self._submit_lock, self._lock:
            if self._shutdown:
                return {"status": "stopped", "workers": 0, "processes": 0}
            self._shutdown = True
            self._plans.clear()
            self._plan_urls.clear()
            processes = tuple(self._processes.items())
            for entry in self._downloads.values():
                if entry["status"] in {"queued", "downloading"}:
                    entry["status"] = "cancelled"
                    entry["finished_at"] = time.time()
            workers = tuple(self._workers)
        for _download_id, process in processes:
            if process.poll() is None:
                process.terminate()
        deadline = time.monotonic() + 5.0
        for _download_id, process in processes:
            if process.poll() is not None:
                continue
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    pass
        drained = 0
        while True:
            try:
                pending = self._queue.get_nowait()
            except queue.Empty:
                break
            else:
                self._queue.task_done()
                if pending is not self._sentinel:
                    drained += 1
        for _worker in workers:
            self._queue.put_nowait(self._sentinel)
        join_deadline = time.monotonic() + 5.0
        for worker in workers:
            worker.join(timeout=max(0.1, join_deadline - time.monotonic()))
        survivors = sum(worker.is_alive() for worker in workers)
        with self._lock:
            self._processes.clear()
        result = {
            "status": "stopped" if survivors == 0 else "degraded",
            "workers": len(workers),
            "worker_survivors": survivors,
            "processes": len(processes),
            "queued_drained": drained,
        }
        self._emit(
            "INFO" if survivors == 0 else "ERROR",
            "model.hub.shutdown",
            "Stopped the Model Hub download authority.",
            details=result,
            outcome=result["status"],
            durable=True,
        )
        if survivors:
            raise RuntimeError("Model Hub workers survived shutdown")
        return result


class ModelHubShutdownParticipant:
    participant_id = "model-hub-downloads"

    def __init__(self, manager: ModelHubDownloadManager) -> None:
        self.manager = manager

    def stop(self) -> Mapping[str, Any]:
        return self.manager.shutdown()


__all__ = [
    "MODEL_HUB_SCHEMA_VERSION",
    "ModelHubConflict",
    "ModelHubDownloadManager",
    "ModelHubError",
    "ModelHubShutdownParticipant",
    "ModelHubUnavailable",
    "model_info",
    "search_models",
]
