"""Optional, offline-first CAS-backed stem separation (`python-audio-separator`).

This module keeps base Agent Rocko lean: no ML libraries or weights are imported
or downloaded unless the user explicitly installs the optional `audio-separator`
runtime and local model weights under `<state_root>/models/audio_separator/`.
All inputs and outputs flow strictly through immutable AR CAS artifacts so the
resulting stems can be dropped straight into VME timelines or Omni engines.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

from .application_services import ApplicationServiceContext, ApplicationServiceError
from .job_document_store import (
    DurableJobDocumentStore,
    JobDocumentConflict,
    JobDocumentSnapshot,
)
from .product_artifacts import (
    ProductArtifactReference,
    ProductArtifactStore,
)
from .product_operation_contracts import normalize_product_idempotency_key


def _stream_file_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _terminate_process_group(proc: subprocess.Popen[Any], *, grace_seconds: float = 5.0) -> None:
    if proc.poll() is not None:
        return
    if os.name == "posix":
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                pass
    else:
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=grace_seconds)
        return
    except subprocess.TimeoutExpired:
        pass
    if os.name == "posix":
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
    else:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        pass


STEM_OPERATION_SCHEMA = "creator.media.audio-stem-separation"
STEM_OPERATION_SCHEMA_VERSION = 1
MAX_STEM_SOURCE_BYTES = 512 * 1024 * 1024
_ARTIFACT_ID_RE = re.compile(r"\Asha256:[0-9a-f]{64}\Z")
_DEVICE_RE = re.compile(r"\A(?:auto|cpu|cuda:[0-9]{1,2})\Z")
_OPERATION_ID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,160}\Z")
_OUTPUT_FORMATS = {
    "wav": "audio/wav",
    "flac": "audio/flac",
}


@dataclass(frozen=True)
class StemModelSpec:
    model_id: str
    display_name: str
    filename: str
    stems: tuple[str, ...]
    architecture: str
    license_id: str
    estimated_vram_mb: int
    notes: str = ""


STEM_MODEL_REGISTRY: Mapping[str, StemModelSpec] = {
    "htdemucs_ft": StemModelSpec(
        model_id="htdemucs_ft",
        display_name="HTDemucs Fine-Tuned (4-stem)",
        filename="htdemucs_ft.yaml",
        stems=("vocals", "drums", "bass", "other"),
        architecture="Demucs",
        license_id="MIT",
        estimated_vram_mb=3072,
        notes="High-accuracy 4-stem music separation (vocals, drums, bass, other).",
    ),
    "htdemucs_6s": StemModelSpec(
        model_id="htdemucs_6s",
        display_name="HTDemucs 6-Stem",
        filename="htdemucs_6s.yaml",
        stems=("vocals", "drums", "bass", "guitar", "piano", "other"),
        architecture="Demucs",
        license_id="MIT",
        estimated_vram_mb=3584,
        notes="6-stem separation adding dedicated guitar and piano stems.",
    ),
    "bs_roformer_vocals": StemModelSpec(
        model_id="bs_roformer_vocals",
        display_name="BS-RoFormer Vocals / Instrumental",
        filename="model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        stems=("vocals", "instrumental"),
        architecture="MDXC",
        license_id="MIT",
        estimated_vram_mb=4096,
        notes="Top-tier vocal vs. instrumental isolation for remixing and VME dialogue cleanup.",
    ),
    "mel_band_roformer_vocals": StemModelSpec(
        model_id="mel_band_roformer_vocals",
        display_name="Mel-Band RoFormer Vocals / Instrumental",
        filename="mel_band_roformer_kim_ft_unwa.ckpt",
        stems=("vocals", "instrumental"),
        architecture="MDXC",
        license_id="MIT",
        estimated_vram_mb=4096,
        notes="Clean vocal extraction with minimal high-frequency bleed.",
    ),
}

DEFAULT_STEM_MODEL_ID = "htdemucs_ft"


def _discover_isolated_separator_python(state_root: Path | None) -> Path | None:
    """Locate an optional isolated `audio-separator` Python interpreter if installed."""
    if state_root is None:
        return None
    component_roots = (
        state_root / "components" / "audio-separator",
        state_root / "components" / "runtime" / "components" / "audio-separator",
        state_root / "components" / "audio.separator",
        state_root / "components" / "runtime" / "components" / "audio.separator",
    )
    interpreter_relpaths = (
        Path("runtime") / "python" / "bin" / "python3.12",
        Path("runtime") / "python" / "bin" / "python3",
        Path("runtime") / "python" / "bin" / "python",
        Path("runtime") / "python" / "python.exe",
        Path("runtime") / "bin" / "python3.12",
        Path("runtime") / "bin" / "python",
        Path("runtime") / "Scripts" / "python.exe",
    )
    for comp_root in component_roots:
        resolved_root = comp_root.resolve(strict=False)
        for rel in interpreter_relpaths:
            cand = comp_root / rel
            if not cand.is_file():
                continue
            try:
                resolved_cand = cand.resolve(strict=True)
            except OSError:
                continue
            if resolved_cand.is_relative_to(resolved_root) and resolved_cand.is_file():
                return cand
    return None


def _default_models_root(state_root: Path | None, fallback_root: Path) -> Path:
    if state_root is not None:
        return (state_root / "models" / "audio_separator").resolve(strict=False)
    return (fallback_root / "models" / "audio_separator").resolve(strict=False)


class StemSeparationRuntime:
    """Optional, fail-closed stem separation service over AR CAS audio artifacts."""

    def __init__(
        self,
        *,
        artifact_store: ProductArtifactStore,
        work_root: Path,
        state_root: Path | None = None,
        models_root: Path | None = None,
        python_executable: Path | None = None,
        worker_runner: Callable[[dict[str, Any], Path, float], dict[str, Any]] | None = None,
    ) -> None:
        self.artifact_store = artifact_store
        self.work_root = Path(work_root).resolve(strict=False)
        self.state_root = None if state_root is None else Path(state_root).resolve(strict=False)
        self.models_root = (
            Path(models_root).resolve(strict=False)
            if models_root is not None
            else _default_models_root(self.state_root, self.work_root)
        )
        self._explicit_python = python_executable
        self._worker_runner = worker_runner
        self._store_lock = threading.RLock()
        self._lock = threading.RLock()
        self._store: DurableJobDocumentStore | None = None
        self._active_procs: dict[str, subprocess.Popen[str]] = {}

    def _jobs(self) -> DurableJobDocumentStore:
        with self._store_lock:
            if self._store is None:
                self.work_root.mkdir(parents=True, exist_ok=True)
                self._store = DurableJobDocumentStore(self.work_root / "stem-separation-jobs.sqlite3")
            return self._store

    def _resolve_python(self) -> tuple[Path | None, str]:
        """Return (python_executable, mode) without importing heavy ML modules."""
        if self._worker_runner is not None:
            return Path(sys.executable), "injected_runner"
        if self._explicit_python is not None and self._explicit_python.is_file():
            return self._explicit_python, "explicit_runtime"
        isolated = _discover_isolated_separator_python(self.state_root)
        if isolated is not None:
            return isolated, "isolated_component"
        if importlib.util.find_spec("audio_separator") is not None:
            return Path(sys.executable), "active_python"
        return None, "unavailable"

    def _model_dir(self, model_id: str) -> Path:
        return self.models_root / model_id

    def _model_installed(self, spec: StemModelSpec) -> tuple[bool, list[str]]:
        model_dir = self._model_dir(spec.model_id)
        target = model_dir / spec.filename
        if target.is_file() and not target.is_symlink() and target.stat().st_size > 0:
            return True, []
        return False, [spec.filename]

    def availability(self) -> dict[str, Any]:
        py_exec, runtime_mode = self._resolve_python()
        runtime_installed = py_exec is not None
        models = []
        any_model_ready = False
        for spec in STEM_MODEL_REGISTRY.values():
            installed, missing = self._model_installed(spec)
            if installed:
                any_model_ready = True
            models.append(
                {
                    "model_id": spec.model_id,
                    "display_name": spec.display_name,
                    "architecture": spec.architecture,
                    "stems": list(spec.stems),
                    "license_id": spec.license_id,
                    "estimated_vram_mb": spec.estimated_vram_mb,
                    "installed": installed,
                    "missing_files": missing,
                    "notes": spec.notes,
                }
            )
        return {
            "optional": True,
            "package": "audio-separator",
            "license": "MIT",
            "runtime_installed": runtime_installed,
            "runtime_mode": runtime_mode,
            "available": bool(runtime_installed and any_model_ready),
            "default_model_id": DEFAULT_STEM_MODEL_ID,
            "output_formats": sorted(_OUTPUT_FORMATS),
            "models": models,
            "downloads_on_use": False,
        }

    def plan(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        source_id = str(payload.get("source_artifact_id") or "").strip()
        if not _ARTIFACT_ID_RE.fullmatch(source_id):
            raise ValueError("source_artifact_id must be a valid sha256 product artifact ID")
        manifest = self.artifact_store.get(source_id)
        if manifest is None:
            raise ApplicationServiceError(
                "media.audio.artifact_missing",
                "Source audio artifact was not found",
                status=404,
            )
        if not str(manifest.media_type).startswith("audio/"):
            raise ValueError("source_artifact_id must reference an audio/* artifact (extract video audio first)")
        if manifest.size_bytes > MAX_STEM_SOURCE_BYTES:
            raise ValueError("source audio artifact exceeds the 512 MiB stem separation bound")

        model_id = str(payload.get("model_id") or DEFAULT_STEM_MODEL_ID).strip()
        spec = STEM_MODEL_REGISTRY.get(model_id)
        if spec is None:
            raise ValueError(f"Unsupported stem separation model_id: {model_id!r}")

        raw_stems = payload.get("stems")
        if raw_stems is None:
            selected_stems = list(spec.stems)
        else:
            if not isinstance(raw_stems, Sequence) or isinstance(raw_stems, (str, bytes)):
                raise ValueError("stems must be an array of stem names")
            selected_stems = [str(s).strip().lower() for s in raw_stems if str(s).strip()]
            if not selected_stems:
                raise ValueError("stems cannot be empty when specified")
            invalid = [s for s in selected_stems if s not in spec.stems]
            if invalid:
                raise ValueError(
                    f"Model {model_id!r} supports stems {list(spec.stems)}, not {invalid}"
                )
            selected_stems = list(dict.fromkeys(selected_stems))

        output_format = str(payload.get("output_format") or "wav").strip().lower()
        if output_format not in _OUTPUT_FORMATS:
            raise ValueError(f"output_format must be one of {sorted(_OUTPUT_FORMATS)}")

        device = str(payload.get("device") or "auto").strip().lower()
        if not _DEVICE_RE.fullmatch(device):
            raise ValueError("device must be 'auto', 'cpu', or 'cuda:<index>'")

        py_exec, runtime_mode = self._resolve_python()
        model_installed, missing_files = self._model_installed(spec)
        blockers: list[dict[str, Any]] = []
        if py_exec is None:
            blockers.append(
                {
                    "code": "media.audio.stem_runtime_unavailable",
                    "message": "Optional audio-separator runtime is not installed. Install the optional audio.separator component to enable stem separation.",
                }
            )
        if not model_installed:
            blockers.append(
                {
                    "code": "media.audio.stem_model_missing",
                    "model_id": spec.model_id,
                    "missing_files": missing_files,
                    "message": f"Model weights for {spec.model_id!r} are not present under local audio_separator models.",
                }
            )

        return {
            "source_artifact_id": source_id,
            "source_size_bytes": manifest.size_bytes,
            "source_media_type": manifest.media_type,
            "model_id": spec.model_id,
            "display_name": spec.display_name,
            "architecture": spec.architecture,
            "stems": selected_stems,
            "output_format": output_format,
            "device": device,
            "estimated_vram_mb": spec.estimated_vram_mb if device != "cpu" else 0,
            "runtime_mode": runtime_mode,
            "ready": not blockers,
            "blockers": blockers,
            "executes": False,
        }

    def _load_optional(self, doc_id: str) -> JobDocumentSnapshot | None:
        try:
            return self._jobs().load(doc_id)
        except KeyError:
            return None

    def _command_id(self, action: str, operation_id: str, salt: str) -> str:
        digest = hashlib.sha256(f"{action}:{operation_id}:{salt}".encode("utf-8")).hexdigest()[:32]
        return f"stem:{action}:{digest}"

    def separate(
        self, context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        plan = self.plan(payload)
        raw_op_id = payload.get("operation_id")
        operation_id = raw_op_id.strip() if isinstance(raw_op_id, str) else ""
        if not _OPERATION_ID_RE.fullmatch(operation_id) or operation_id in {".", ".."}:
            raise ValueError(
                "operation_id must match ^[A-Za-z0-9._-]{1,160}$ without path separators"
            )
        idem = normalize_product_idempotency_key(payload.get("idempotency_key"))

        request_hash = hashlib.sha256(
            json.dumps(
                {
                    "source_artifact_id": plan["source_artifact_id"],
                    "model_id": plan["model_id"],
                    "stems": plan["stems"],
                    "output_format": plan["output_format"],
                    "device": plan["device"],
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        store = self._jobs()
        doc_id = f"stem:{operation_id}"
        existing = self._load_optional(doc_id)
        if existing is not None:
            doc = existing.document
            if doc.get("owner_id") != context.principal.principal_id:
                raise ApplicationServiceError(
                    "media.audio.forbidden", "Operation belongs to another principal", status=403
                )
            if doc.get("idempotency_key") != idem or doc.get("request_sha256") != request_hash:
                raise ApplicationServiceError(
                    "media.audio.idempotency_conflict",
                    "operation_id is already bound to a different stem separation request",
                    status=409,
                )
            return dict(doc.get("public_result") or {"operation_id": operation_id, "state": doc.get("state")})

        # Fail closed BEFORE creating any job work if runtime or weights are absent.
        if not plan["ready"]:
            first = plan["blockers"][0]
            status_code = 503 if first["code"] == "media.audio.stem_runtime_unavailable" else 409
            raise ApplicationServiceError(first["code"], first["message"], status=status_code)

        spec = STEM_MODEL_REGISTRY[plan["model_id"]]
        if context.cancelled():
            raise ApplicationServiceError(
                "media.audio.stem_cancelled",
                "Stem separation was cancelled",
                status=409,
            )
        source_manifest, source_path = self.artifact_store.resolve_verified_path(
            plan["source_artifact_id"], cancel_check=context.cancelled
        )
        model_dir = self._model_dir(spec.model_id)
        model_file = model_dir / spec.filename
        model_sha256 = _stream_file_sha256(model_file)

        now_ns = time.time_ns()
        initial_doc = {
            "schema": STEM_OPERATION_SCHEMA,
            "schema_version": STEM_OPERATION_SCHEMA_VERSION,
            "operation_id": operation_id,
            "owner_id": context.principal.principal_id,
            "idempotency_key": idem,
            "request_sha256": request_hash,
            "state": "running",
            "plan": plan,
            "created_at_ns": now_ns,
            "updated_at_ns": now_ns,
            "public_result": None,
        }
        snap = store.create(
            doc_id,
            initial_doc,
            document_schema=STEM_OPERATION_SCHEMA,
            document_schema_version=STEM_OPERATION_SCHEMA_VERSION,
            command_id=self._command_id("create", operation_id, idem),
        )

        scratch_parent = self.work_root / ".stem-scratch"
        scratch_parent.mkdir(parents=True, exist_ok=True)
        scratch_dir = Path(tempfile.mkdtemp(prefix=f"stem-{operation_id[:24]}-", dir=str(scratch_parent)))
        try:
            job_spec = {
                "source_path": str(source_path),
                "output_dir": str(scratch_dir / "out"),
                "model_dir": str(model_dir),
                "model_filename": spec.filename,
                "stems": list(plan["stems"]),
                "output_format": plan["output_format"],
                "device": plan["device"],
            }
            (scratch_dir / "out").mkdir(parents=True, exist_ok=True)
            worker_out = self._run_worker(
                operation_id,
                job_spec,
                scratch_dir,
                timeout_seconds=1800.0,
                cancel_check=context.cancelled,
            )

            imported_stems: list[dict[str, Any]] = []
            created_refs: list[ProductArtifactReference] = []
            media_type = _OUTPUT_FORMATS[plan["output_format"]]
            stem_files = worker_out.get("stems") or {}
            if not isinstance(stem_files, Mapping) or not stem_files:
                raise RuntimeError("Stem separation worker produced no output stem files")

            for stem_name in plan["stems"]:
                raw_path = stem_files.get(stem_name)
                if not raw_path:
                    raise RuntimeError(f"Expected stem '{stem_name}' was not produced by worker")
                out_file = Path(str(raw_path)).resolve()
                if not out_file.is_relative_to(scratch_dir.resolve()) or not out_file.is_file():
                    raise RuntimeError(f"Stem output path for '{stem_name}' is invalid")
                if out_file.stat().st_size <= 0:
                    raise RuntimeError(f"Stem output for '{stem_name}' is empty")
                art_manifest = self.artifact_store.put_file(
                    out_file,
                    media_type=media_type,
                    producer="agent-rocko.media.audio.stem_separation",
                    operation_id=operation_id,
                    job_id=f"stem:{operation_id}",
                    parent_artifact_ids=(source_manifest.artifact_id,),
                    provenance={
                        "model_id": spec.model_id,
                        "model_sha256": model_sha256,
                        "stem": stem_name,
                    },
                    metadata={"stem": stem_name, "model_id": spec.model_id},
                    created_at_ns=time.time_ns(),
                )
                ref = ProductArtifactReference(
                    reference_id=f"stem:{operation_id}:{stem_name}",
                    artifact_id=art_manifest.artifact_id,
                    owner_kind="operation",
                    owner_id=operation_id,
                    purpose=f"audio-stem-{stem_name}",
                    created_at_ns=time.time_ns(),
                    retain_until_ns=None,
                )
                ref, _ = self.artifact_store.ensure_reference(ref)
                created_refs.append(ref)
                pub_manifest = art_manifest.as_dict()
                pub_manifest.pop("relative_path", None)
                imported_stems.append(
                    {
                        "stem": stem_name,
                        "artifact": pub_manifest,
                        "artifact_reference": ref.as_dict(),
                    }
                )

            public_result = {
                "operation_id": operation_id,
                "state": "completed",
                "source_artifact_id": source_manifest.artifact_id,
                "model": {
                    "model_id": spec.model_id,
                    "display_name": spec.display_name,
                    "sha256": model_sha256,
                    "license_id": spec.license_id,
                },
                "output_format": plan["output_format"],
                "stems": imported_stems,
            }
            try:
                store.save(
                    doc_id,
                    {
                        **initial_doc,
                        "state": "completed",
                        "updated_at_ns": time.time_ns(),
                        "public_result": public_result,
                    },
                    expected_revision=snap.revision,
                    command_id=self._command_id("complete", operation_id, idem),
                )
            except JobDocumentConflict:
                latest = store.load(doc_id)
                if latest.document.get("state") == "cancelled":
                    raise ApplicationServiceError(
                        "media.audio.stem_cancelled",
                        "Stem separation was cancelled",
                        status=409,
                    ) from None
                raise
            return public_result
        except Exception as exc:
            failed_state = "cancelled" if "cancelled" in str(exc).lower() else "failed"
            try:
                latest = store.load(doc_id)
            except KeyError:
                latest = None
            if latest is not None and latest.document.get("state") == "cancelled":
                if isinstance(exc, ApplicationServiceError):
                    raise
                raise ApplicationServiceError(
                    "media.audio.stem_cancelled",
                    "Stem separation was cancelled",
                    status=409,
                ) from None
            if latest is not None and latest.document.get("state") == "running":
                try:
                    store.save(
                        doc_id,
                        {
                            **latest.document,
                            "state": failed_state,
                            "updated_at_ns": time.time_ns(),
                            "error": str(exc)[:500],
                            "public_result": {
                                "operation_id": operation_id,
                                "state": failed_state,
                                "error": str(exc)[:500],
                            },
                        },
                        expected_revision=latest.revision,
                        command_id=self._command_id(failed_state, operation_id, str(time.time_ns())),
                    )
                except JobDocumentConflict:
                    current = store.load(doc_id)
                    if current.document.get("state") == "cancelled":
                        if isinstance(exc, ApplicationServiceError):
                            raise
                        raise ApplicationServiceError(
                            "media.audio.stem_cancelled",
                            "Stem separation was cancelled",
                            status=409,
                        ) from None
            if isinstance(exc, ApplicationServiceError):
                raise
            raise ApplicationServiceError(
                "media.audio.stem_failed", str(exc)[:400], status=503
            ) from None
        finally:
            with self._lock:
                self._active_procs.pop(operation_id, None)
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def _run_worker(
        self,
        operation_id: str,
        job_spec: dict[str, Any],
        scratch_dir: Path,
        *,
        timeout_seconds: float,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if self._worker_runner is not None:
            return self._worker_runner(job_spec, scratch_dir, timeout_seconds)

        py_exec, _mode = self._resolve_python()
        if py_exec is None:
            raise ApplicationServiceError(
                "media.audio.stem_runtime_unavailable",
                "Optional audio-separator runtime is not installed",
                status=503,
            )
        worker_script = Path(__file__).with_name("media_audio_stem_worker.py")
        cache_dir = scratch_dir / "tmp"
        cache_dir.mkdir(parents=True, exist_ok=True)
        xdg_cache = os.environ.get("XDG_CACHE_HOME")
        if not xdg_cache:
            xdg_path = cache_dir / "xdg"
            xdg_path.mkdir(parents=True, exist_ok=True)
            xdg_cache = str(xdg_path)
        torch_home = os.environ.get("TORCH_HOME")
        if not torch_home:
            torch_path = cache_dir / "torch"
            torch_path.mkdir(parents=True, exist_ok=True)
            torch_home = str(torch_path)
        env = {
            "PATH": os.environ.get("PATH", ""),
            "TEMP": str(cache_dir),
            "TMP": str(cache_dir),
            "TMPDIR": str(cache_dir),
            "XDG_CACHE_HOME": xdg_cache,
            "TORCH_HOME": torch_home,
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "AUDIO_SEPARATOR_OFFLINE": "1",
            "NO_PROXY": "*",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for passthrough_key in ("LD_LIBRARY_PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT"):
            passthrough_val = os.environ.get(passthrough_key)
            if passthrough_val:
                env[passthrough_key] = passthrough_val
        device = str(job_spec.get("device") or "auto").lower()
        if device == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = ""
        elif device.startswith("cuda:"):
            env["CUDA_VISIBLE_DEVICES"] = device.split(":", 1)[1]
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "env": env,
        }
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True
        if cancel_check is not None and cancel_check():
            raise ApplicationServiceError(
                "media.audio.stem_cancelled",
                "Stem separation was cancelled",
                status=409,
            )
        proc = subprocess.Popen(
            [str(py_exec), "-I", "-B", str(worker_script)],
            **popen_kwargs,
        )
        with self._lock:
            self._active_procs[operation_id] = proc
        payload_text: str | None = json.dumps(job_spec) + "\n"
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        stdout = ""
        stderr = ""
        try:
            while True:
                if cancel_check is not None and cancel_check():
                    _terminate_process_group(proc, grace_seconds=2.0)
                    try:
                        proc.communicate(timeout=2.0)
                    except Exception:
                        pass
                    raise ApplicationServiceError(
                        "media.audio.stem_cancelled",
                        "Stem separation was cancelled",
                        status=409,
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate_process_group(proc, grace_seconds=2.0)
                    try:
                        proc.communicate(timeout=2.0)
                    except Exception:
                        pass
                    raise RuntimeError("Stem separation timed out") from None
                try:
                    stdout, stderr = proc.communicate(
                        input=payload_text, timeout=min(0.2, remaining)
                    )
                    break
                except subprocess.TimeoutExpired:
                    payload_text = None
        finally:
            with self._lock:
                if self._active_procs.get(operation_id) is proc:
                    self._active_procs.pop(operation_id, None)
        if proc.returncode != 0:
            raise RuntimeError(
                f"Stem separation worker exited with {proc.returncode}: {(stderr or stdout).strip()[:300]}"
            )
        line = stdout.strip().splitlines()[-1] if stdout.strip() else ""
        if not line:
            raise RuntimeError("Stem separation worker returned no JSON result")
        parsed = json.loads(line)
        if not isinstance(parsed, dict) or not parsed.get("ok"):
            raise RuntimeError(str((parsed or {}).get("error") or "Stem separation failed"))
        return parsed

    def status(self, context: ApplicationServiceContext, operation_id: str) -> dict[str, Any]:
        snap = self._require_owned(context, operation_id)
        doc = snap.document
        return dict(doc.get("public_result") or {"operation_id": operation_id, "state": doc.get("state")})

    def cancel(self, context: ApplicationServiceContext, operation_id: str) -> dict[str, Any]:
        snap = self._require_owned(context, operation_id)
        with self._lock:
            proc = self._active_procs.get(operation_id)
        if proc is not None and proc.poll() is None:
            _terminate_process_group(proc, grace_seconds=5.0)
        doc = snap.document
        if doc.get("state") == "running":
            updated = {
                **doc,
                "state": "cancelled",
                "updated_at_ns": time.time_ns(),
                "public_result": {"operation_id": operation_id, "state": "cancelled"},
            }
            try:
                self._jobs().save(
                    f"stem:{operation_id}",
                    updated,
                    expected_revision=snap.revision,
                    command_id=self._command_id("cancel", operation_id, str(time.time_ns())),
                )
                return dict(updated["public_result"])
            except JobDocumentConflict:
                latest = self._require_owned(context, operation_id)
                latest_doc = latest.document
                return dict(
                    latest_doc.get("public_result")
                    or {"operation_id": operation_id, "state": latest_doc.get("state")}
                )
        return dict(doc.get("public_result") or {"operation_id": operation_id, "state": doc.get("state")})

    def recover(self, context: ApplicationServiceContext, operation_id: str) -> dict[str, Any]:
        snap = self._require_owned(context, operation_id)
        doc = snap.document
        with self._lock:
            is_active = operation_id in self._active_procs
        if doc.get("state") == "running" and not is_active:
            updated = {
                **doc,
                "state": "failed",
                "updated_at_ns": time.time_ns(),
                "error": "Stem separation worker did not survive restart; retry with a new operation_id.",
                "public_result": {
                    "operation_id": operation_id,
                    "state": "failed",
                    "error": "Stem separation worker did not survive restart; retry with a new operation_id.",
                },
            }
            self._jobs().save(
                f"stem:{operation_id}",
                updated,
                expected_revision=snap.revision,
                command_id=self._command_id("recover", operation_id, str(time.time_ns())),
            )
            return dict(updated["public_result"])
        return dict(doc.get("public_result") or {"operation_id": operation_id, "state": doc.get("state")})

    def _require_owned(self, context: ApplicationServiceContext, operation_id: str) -> JobDocumentSnapshot:
        snap = self._load_optional(f"stem:{operation_id}")
        if snap is None:
            raise ApplicationServiceError(
                "media.audio.operation_missing", "Stem separation operation was not found", status=404
            )
        if snap.document.get("owner_id") != context.principal.principal_id:
            raise ApplicationServiceError(
                "media.audio.forbidden", "Operation belongs to another principal", status=403
            )
        return snap
