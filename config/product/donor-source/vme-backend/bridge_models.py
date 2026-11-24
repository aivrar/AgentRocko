"""Pinned, explicit quality-model acquisition and readiness registry."""
from __future__ import annotations

import copy
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

import bridge_acquisition
from bridge_core import MODELS_DIR, env_int, log
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    bounded_payload,
    run_process,
    standardize_job_snapshot,
)


QUALITY_MODELS_ROOT = MODELS_DIR / "quality"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
QUALITY_MODELS_ROOT.mkdir(parents=True, exist_ok=True)

MODEL_REGISTRY: dict[str, dict] = {
    "realesrgan-x4plus-onnx": {
        "id": "realesrgan-x4plus-onnx",
        "name": "Real-ESRGAN x4plus ONNX",
        "task": "upscale",
        "repo_id": "tamnvcc/RealESRGAN-onnx",
        "repo_type": "model",
        "revision": "9db3ad961ee48bcc08750aceed689920f2e60e62",
        "source": "https://huggingface.co/tamnvcc/RealESRGAN-onnx",
        "license": "upstream model card does not declare a license; review before redistribution",
        "expected_bytes": 33_606_180,
        "max_install_bytes": 64 * 1024 * 1024,
        "compatibility": ["onnxruntime", "float16", "Windows x64", "Linux x64"],
        "previous_versions": {},
        "scale": 4,
        "runtime": "onnxruntime",
        "files": [{
            "path": "onnx/RealESRGAN_x4plus.fp16.onnx",
            "bytes": 33_606_180,
            "sha256": "0a06c68f463a14bf5563b78d77d61ba4394024e148383c4308d6d3783eac2dc5",
            "source": (
                "https://huggingface.co/tamnvcc/RealESRGAN-onnx/resolve/"
                "9db3ad961ee48bcc08750aceed689920f2e60e62/"
                "onnx/RealESRGAN_x4plus.fp16.onnx?download=true"
            ),
        }],
        "notes": "Staged for ONNX Runtime based upscaling pipelines.",
    },
    "rife-fp32-onnx": {
        "id": "rife-fp32-onnx",
        "name": "RIFE FP32 ONNX",
        "task": "fps",
        "repo_id": "FuryTMP/RIFE_fp32",
        "repo_type": "model",
        "revision": "e780e8114e1d574ba285a2450386141c40b0f6eb",
        "source": "https://huggingface.co/FuryTMP/RIFE_fp32",
        "license": "MIT",
        "expected_bytes": 21_604_631,
        "max_install_bytes": 48 * 1024 * 1024,
        "compatibility": ["onnxruntime", "float32", "Windows x64", "Linux x64"],
        "previous_versions": {},
        "runtime": "onnxruntime",
        "files": [{
            "path": "RIFE_fp32.onnx",
            "bytes": 21_604_631,
            "sha256": "6a31074c0f588648982b5e828aee6c27e005015a712a46ea63da48c65fa9a26b",
            "source": (
                "https://huggingface.co/FuryTMP/RIFE_fp32/resolve/"
                "e780e8114e1d574ba285a2450386141c40b0f6eb/"
                "RIFE_fp32.onnx?download=true"
            ),
        }],
        "notes": "Staged for RIFE frame interpolation. ffmpeg minterpolate is used if no RIFE runtime is wired.",
    },
}

_download_lock = threading.Lock()
_integrity_cache_lock = threading.Lock()
_integrity_cache: dict[str, dict] = {}


def _model_dir(model_id: str) -> Path:
    active = _active_model_path(model_id)
    if active is not None:
        return active
    meta = MODEL_REGISTRY.get(model_id) or {}
    revision = str(meta.get("revision") or "missing")
    return _model_asset_root(model_id) / "versions" / revision


def _model_asset_root(model_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", str(model_id or "")).strip(".-")
    if not safe:
        raise ValueError("invalid model id")
    return QUALITY_MODELS_ROOT / safe


def _active_model_path(model_id: str) -> Path | None:
    root = _model_asset_root(model_id)
    active = bridge_acquisition.read_active(root)
    if not active.get("ok"):
        return None
    try:
        candidate = Path(str(active.get("path") or "")).resolve()
        candidate.relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    return candidate if candidate.is_dir() else None


MARKER_NAME = "vme_model.json"
INCOMPLETE_NAME = ".download_incomplete.json"
_NON_PAYLOAD = {"README.md", ".gitattributes", "manifest.json", MARKER_NAME, INCOMPLETE_NAME}
_HASH_CHUNK_BYTES = 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$", re.I)


def _payload_files(path: Path) -> list[Path]:
    if not path.exists():
        return []
    files: list[Path] = []
    for p in path.rglob("*"):
        if (
            p.is_file()
            and p.name not in _NON_PAYLOAD
            and not p.name.lower().endswith(".part")
            and ".cache" not in p.parts
        ):
            files.append(p)
    return sorted(files, key=lambda p: _rel_payload_path(path, p))


def _payload_stats(path: Path, files: list[Path] | None = None) -> tuple[int, int]:
    payload = files if files is not None else _payload_files(path)
    size = 0
    for p in payload:
        try:
            size += p.stat().st_size
        except OSError:
            pass
    return len(payload), size


def _has_payload(path: Path) -> bool:
    return _payload_stats(path)[0] > 0


def _rel_payload_path(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(_HASH_CHUNK_BYTES)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _read_json_file(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _payload_fingerprint(root: Path, files: list[Path]) -> tuple:
    rows = []
    for path in files:
        try:
            st = path.stat()
        except OSError:
            continue
        rows.append((_rel_payload_path(root, path), int(st.st_size), int(st.st_mtime_ns)))
    return tuple(rows)


def _file_stat_fingerprint(path: Path) -> tuple:
    try:
        st = path.stat()
        return True, int(st.st_size), int(st.st_mtime_ns)
    except OSError:
        return False, 0, 0


def _write_incomplete_marker(local_dir: Path, model_id: str, meta: dict) -> None:
    _atomic_write_json(local_dir / INCOMPLETE_NAME, {
        "schema": 1,
        "id": model_id,
        "repo_id": meta.get("repo_id", ""),
        "started_at": _utc_now(),
        "status": "incomplete",
    })


def _clear_incomplete_marker(local_dir: Path) -> None:
    try:
        (local_dir / INCOMPLETE_NAME).unlink()
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("could not remove model incomplete marker %s: %s", local_dir, e)


def _validate_model_runtime(
    local_dir: Path,
    meta: dict,
    file_specs: list[bridge_acquisition.FileSpec],
) -> dict:
    """Load production ONNX graphs before they can become the active version."""
    runtime = str(meta.get("runtime") or "").strip()
    if runtime != "onnxruntime":
        return {
            "validated": True,
            "runtime": runtime or "not-declared",
            "method": "not-applicable",
            "files": [],
        }
    try:
        import onnxruntime
    except Exception as exc:
        raise RuntimeError(
            "onnxruntime is required to validate an optional ONNX model before activation"
        ) from exc
    available = list(onnxruntime.get_available_providers())
    if "CPUExecutionProvider" not in available:
        raise RuntimeError("onnxruntime CPUExecutionProvider is unavailable for model validation")
    loaded: list[dict] = []
    for spec in file_specs:
        if not spec.path.casefold().endswith(".onnx"):
            continue
        model_path = local_dir / Path(spec.path)
        try:
            session = onnxruntime.InferenceSession(
                str(model_path),
                providers=["CPUExecutionProvider"],
            )
            inputs = [str(item.name) for item in session.get_inputs()]
            outputs = [str(item.name) for item in session.get_outputs()]
        except Exception as exc:
            raise RuntimeError(f"ONNX model load validation failed for {spec.path}: {exc}") from exc
        finally:
            if "session" in locals():
                del session
        if not outputs:
            raise RuntimeError(f"ONNX model exposes no outputs: {spec.path}")
        loaded.append({"path": spec.path, "inputs": inputs, "outputs": outputs})
    if not loaded:
        raise RuntimeError("ONNX model declaration contains no loadable .onnx payload")
    return {
        "validated": True,
        "runtime": "onnxruntime",
        "runtime_version": str(getattr(onnxruntime, "__version__", "")),
        "provider": "CPUExecutionProvider",
        "files": loaded,
    }


def _write_model_marker(
    local_dir: Path,
    model_id: str,
    meta: dict,
    snapshot_path: str,
    runtime_validation: dict,
) -> dict:
    declared = meta.get("files") if isinstance(meta.get("files"), list) else []
    manifest_files = []
    if declared:
        current = {_rel_payload_path(local_dir, path): path for path in _payload_files(local_dir)}
        for raw in declared:
            spec = bridge_acquisition.FileSpec.from_mapping(raw)
            payload = current.get(spec.path)
            if payload is None:
                raise RuntimeError(f"model acquisition is missing declared file: {spec.path}")
            st = payload.stat()
            actual = _sha256_file(payload)
            if int(st.st_size) != spec.bytes or actual != spec.sha256:
                raise RuntimeError(f"model acquisition does not match pinned file: {spec.path}")
            manifest_files.append(spec.public())
        extras = sorted(set(current) - {str(item["path"]) for item in manifest_files})
        if extras:
            raise RuntimeError("model acquisition contains undeclared payload file(s): " + ", ".join(extras[:8]))
    else:
        # Kept only for fixture registries used by resource-lifecycle tests.
        # Production registry entries always carry immutable remote hashes.
        for payload in _payload_files(local_dir):
            st = payload.stat()
            manifest_files.append({
                "path": _rel_payload_path(local_dir, payload),
                "bytes": int(st.st_size),
                "sha256": _sha256_file(payload),
                "source": "test-fixture",
            })
    marker = {
        "schema": 3,
        "id": model_id,
        "repo_id": meta.get("repo_id", ""),
        "repo_type": meta.get("repo_type", "model"),
        "revision": str(meta.get("revision") or ""),
        "source": str(meta.get("source") or meta.get("repo_id") or ""),
        "license": str(meta.get("license") or "unspecified"),
        "compatibility": list(meta.get("compatibility") or []),
        "install_path": str(snapshot_path),
        "expected_bytes": int(meta.get("expected_bytes") or sum(int(item["bytes"]) for item in manifest_files)),
        "acquired_at": _utc_now(),
        "verified_at": _utc_now(),
        "runtime_validation": copy.deepcopy(runtime_validation),
        "files": manifest_files,
    }
    _atomic_write_json(local_dir / MARKER_NAME, marker)
    with _integrity_cache_lock:
        _integrity_cache.pop(model_id, None)
    return marker


def _model_integrity(model_id: str, path: Path, files: list[Path] | None = None) -> dict:
    payload = files if files is not None else _payload_files(path)
    payload_count, payload_size = _payload_stats(path, payload)
    marker_path = path / MARKER_NAME
    incomplete_path = path / INCOMPLETE_NAME
    cache_fp = (
        _payload_fingerprint(path, payload),
        _file_stat_fingerprint(marker_path),
        _file_stat_fingerprint(incomplete_path),
    )
    with _integrity_cache_lock:
        cached = _integrity_cache.get(model_id)
        if cached and cached.get("_fingerprint") == cache_fp:
            result = copy.deepcopy(cached["result"])
            return result

    errors: list[str] = []
    marker = _read_json_file(marker_path)
    incomplete = incomplete_path.exists()
    marker_files = marker.get("files") if isinstance(marker.get("files"), list) else []
    current_by_rel = {_rel_payload_path(path, p): p for p in payload}

    if payload_count <= 0:
        status = "incomplete" if incomplete else "missing"
        ok = False
    elif not marker_files:
        status = "incomplete" if incomplete else "unverified"
        ok = False
        if incomplete:
            errors.append("download incomplete marker is present")
        else:
            errors.append("integrity marker is missing or does not contain file hashes")
    else:
        marker_by_rel = {}
        for item in marker_files:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("path") or "").strip()
            if rel:
                marker_by_rel[rel] = item
        for rel, item in marker_by_rel.items():
            payload_path = current_by_rel.get(rel)
            if payload_path is None:
                errors.append(f"missing payload file: {rel}")
                continue
            try:
                st = payload_path.stat()
            except OSError as e:
                errors.append(f"cannot stat payload file {rel}: {e}")
                continue
            expected_bytes = item.get("bytes")
            try:
                expected_size = int(expected_bytes)
            except (TypeError, ValueError):
                errors.append(f"invalid marker byte size: {rel}")
                continue
            expected_sha = str(item.get("sha256") or "").lower()
            if expected_size != int(st.st_size):
                errors.append(f"size mismatch: {rel}")
                continue
            if not _SHA256_RE.match(expected_sha):
                errors.append(f"invalid marker sha256: {rel}")
                continue
            if _sha256_file(payload_path).lower() != expected_sha:
                errors.append(f"sha256 mismatch: {rel}")
        extra = sorted(set(current_by_rel) - set(marker_by_rel))
        if extra:
            errors.append("untracked payload file(s): " + ", ".join(extra[:8]))
        status = "mismatch" if errors else "verified"
        ok = not errors

    result = {
        "status": status,
        "ok": ok,
        "payload_files": payload_count,
        "payload_bytes": payload_size,
        "marker": str(marker_path) if marker_path.exists() else "",
        "incomplete_marker": str(incomplete_path) if incomplete else "",
        "stale_incomplete_marker": bool(incomplete and status == "verified"),
        "verified_at": str(marker.get("verified_at") or ""),
        "repo_id": str(marker.get("repo_id") or ""),
        "files": marker_files if status in {"verified", "mismatch"} else [],
        "errors": errors[:20],
    }
    with _integrity_cache_lock:
        _integrity_cache[model_id] = {
            "_fingerprint": cache_fp,
            "result": copy.deepcopy(result),
        }
    return result


def _declared_model_version(meta: dict, revision: str) -> dict | None:
    if revision and revision == str(meta.get("revision") or ""):
        return meta
    history = meta.get("previous_versions")
    if isinstance(history, dict):
        raw = history.get(revision)
        if isinstance(raw, dict):
            merged = dict(meta)
            merged.update(raw)
            merged["revision"] = revision
            return merged
    return None


def _model_contract_status(model_id: str, path: Path, integrity: dict, meta: dict) -> dict:
    """Require local hashes *and* the immutable upstream declaration."""
    errors: list[str] = []
    marker = _read_json_file(path / MARKER_NAME)
    acquisition = _read_json_file(path / "manifest.json")
    marker_revision = str(marker.get("revision") or "")
    declared_meta = _declared_model_version(meta, marker_revision)
    revision = str((declared_meta or {}).get("revision") or "")
    expected_specs: list[bridge_acquisition.FileSpec] = []
    try:
        expected_specs = [
            bridge_acquisition.FileSpec.from_mapping(raw)
            for raw in ((declared_meta or {}).get("files") or [])
        ]
    except bridge_acquisition.AcquisitionError as exc:
        errors.append(f"registry metadata invalid: {exc}")
    if not revision or not expected_specs:
        errors.append("registry lacks a pinned revision/file manifest")
    if declared_meta is None:
        errors.append("installed model revision is not declared by the current/rollback registry")
    marker_files = marker.get("files") if isinstance(marker.get("files"), list) else []
    marker_by_path = {str(row.get("path") or ""): row for row in marker_files if isinstance(row, dict)}
    if set(marker_by_path) != {item.path for item in expected_specs}:
        errors.append("installed model file set does not match registry pin")
    else:
        for expected in expected_specs:
            row = marker_by_path.get(expected.path) or {}
            try:
                row_bytes = int(row.get("bytes"))
            except (TypeError, ValueError):
                row_bytes = -1
            if row_bytes != expected.bytes or str(row.get("sha256") or "").lower() != expected.sha256:
                errors.append(f"installed model pin mismatch: {expected.path}")
    if acquisition.get("schema") != bridge_acquisition.ACQUISITION_SCHEMA:
        errors.append("versioned acquisition manifest is missing")
    if str(acquisition.get("version") or "") != revision:
        errors.append("acquisition version does not match registry revision")
    if str(acquisition.get("asset_id") or "") != model_id:
        errors.append("acquisition asset id does not match model")
    if str(meta.get("runtime") or "") == "onnxruntime":
        runtime_validation = marker.get("runtime_validation")
        loaded = runtime_validation.get("files") if isinstance(runtime_validation, dict) else []
        if (
            not isinstance(runtime_validation, dict)
            or runtime_validation.get("validated") is not True
            or runtime_validation.get("runtime") != "onnxruntime"
            or not isinstance(loaded, list)
            or not loaded
        ):
            errors.append("installed ONNX model lacks successful pre-activation load validation")
    active = _active_model_path(model_id)
    if active is None or active.resolve() != path.resolve():
        errors.append("model version is not atomically active")
    if not integrity.get("ok"):
        errors.extend(str(item) for item in (integrity.get("errors") or [])[:10])
    return {
        "ok": not errors,
        "status": "verified" if not errors else "mismatch",
        "errors": errors[:20],
        "revision": marker_revision,
        "current_revision": marker_revision == str(meta.get("revision") or ""),
        "license": str(marker.get("license") or (declared_meta or meta).get("license") or ""),
        "source": str(marker.get("source") or (declared_meta or meta).get("source") or ""),
        "acquired_at": str(marker.get("acquired_at") or ""),
        "manifest": str(path / "manifest.json") if (path / "manifest.json").is_file() else "",
    }


def _runtime_available(runtime: str) -> bool:
    if runtime == "onnxruntime":
        try:
            import onnxruntime  # noqa: F401
            return True
        except Exception:
            return False
    return bool(shutil.which(runtime))


def _onnx_providers() -> list[str]:
    try:
        import onnxruntime
        return list(onnxruntime.get_available_providers())
    except Exception:
        return []


def list_models() -> list[dict]:
    out: list[dict] = []
    for model_id, meta in MODEL_REGISTRY.items():
        path = _model_dir(model_id)
        payload_files = _payload_files(path)
        payload_count, payload_size = _payload_stats(path, payload_files)
        integrity = _model_integrity(model_id, path, payload_files)
        contract = _model_contract_status(model_id, path, integrity, meta)
        legacy_path = MODELS_DIR / model_id
        legacy_files = _payload_files(legacy_path)
        legacy_count, legacy_bytes = _payload_stats(legacy_path, legacy_files)
        runtime_available = _runtime_available(str(meta.get("runtime") or ""))
        installed = bool(contract.get("ok"))
        item = copy.deepcopy(meta)
        item["path"] = str(path)
        item["asset_root"] = str(_model_asset_root(model_id))
        item["destination"] = str(path)
        item["installed"] = installed
        item["active_revision"] = str(contract.get("revision") or "")
        item["update_available"] = bool(installed and not contract.get("current_revision"))
        item["ready"] = bool(installed and runtime_available)
        item["payload_present"] = payload_count > 0 or legacy_count > 0
        item["payload_files"] = payload_count
        item["payload_bytes"] = payload_size
        item["expected_bytes"] = int(meta.get("expected_bytes") or 0)
        item["disk_need_bytes"] = int(meta.get("max_install_bytes") or meta.get("expected_bytes") or 0)
        item["legacy_unversioned"] = legacy_count > 0
        item["legacy_path"] = str(legacy_path) if legacy_count else ""
        item["legacy_payload_files"] = legacy_count
        item["legacy_payload_bytes"] = legacy_bytes
        item["runtime_available"] = runtime_available
        base_integrity = str(integrity.get("status") or "missing")
        if installed:
            item["integrity_status"] = "verified"
        elif legacy_count and not payload_count:
            item["integrity_status"] = "legacy_unversioned"
        elif base_integrity in {"missing", "incomplete", "unverified"}:
            item["integrity_status"] = base_integrity
        else:
            # A locally hashed tree can still fail the stronger versioned
            # acquisition/pointer contract.  Surface that as a mismatch while
            # preserving truthful missing/incomplete states above.
            item["integrity_status"] = str(contract.get("status") or base_integrity)
        item["integrity"] = {**integrity, "contract": contract}
        item["download_required"] = not installed
        item["recoverable"] = integrity.get("status") in {
            "missing", "incomplete", "mismatch", "unverified",
        } or legacy_count > 0
        if not installed:
            item["availability"] = item["integrity_status"]
        elif not runtime_available:
            item["availability"] = "runtime_missing"
        else:
            item["availability"] = "ready"
        if meta.get("runtime") == "onnxruntime":
            providers = _onnx_providers()
            item["execution_providers"] = providers
            item["gpu_runtime_available"] = any(p in providers for p in (
                "CUDAExecutionProvider", "DmlExecutionProvider",
                "ROCMExecutionProvider", "TensorrtExecutionProvider",
                "OpenVINOExecutionProvider", "CoreMLExecutionProvider",
            ))
        out.append(item)
    return out


def list_models_fast() -> list[dict]:
    """Return model registry metadata without scanning payloads or runtimes."""
    out: list[dict] = []
    for model_id, meta in MODEL_REGISTRY.items():
        path = _model_dir(model_id)
        item = copy.deepcopy(meta)
        item["path"] = str(path)
        item["asset_root"] = str(_model_asset_root(model_id))
        item["destination"] = str(path)
        item["installed"] = False
        item["ready"] = False
        item["payload_present"] = False
        item["payload_files"] = 0
        item["payload_bytes"] = 0
        item["expected_bytes"] = int(meta.get("expected_bytes") or 0)
        item["disk_need_bytes"] = int(meta.get("max_install_bytes") or meta.get("expected_bytes") or 0)
        item["runtime_available"] = False
        item["integrity_status"] = "not_checked"
        item["integrity"] = {"status": "not_checked"}
        item["download_required"] = True
        item["recoverable"] = True
        item["availability"] = "not_checked"
        out.append(item)
    return out


def quality_status() -> dict:
    models = list_models()
    onnx_available = _runtime_available("onnxruntime")
    providers = _onnx_providers() if onnx_available else []
    ready_models = [m for m in models if m.get("ready")]
    if ready_models:
        status = "ready"
    elif not onnx_available:
        status = "runtime_unavailable"
    elif any(m.get("payload_present") for m in models):
        status = "models_need_verification"
    else:
        status = "models_missing"
    try:
        disk = shutil.disk_usage(str(QUALITY_MODELS_ROOT))
        storage = {
            "total_bytes": int(disk.total),
            "free_bytes": int(disk.free),
            "used_bytes": int(disk.used),
        }
    except OSError as exc:
        storage = {"error": str(exc)[:300]}
    return {
        "status": status,
        "ready": bool(ready_models),
        "models_dir": str(MODELS_DIR),
        "runtime": {
            "onnxruntime_available": onnx_available,
            "execution_providers": providers,
        },
        "policy": {
            "bundled": False,
            "download_on_demand": True,
            "implicit_render_download": False,
            "explicit_confirmation_required": True,
            "cache_scope": "app-local",
            "persistence_scope": "data-dir",
            "transport": "pinned-direct-files",
            "versioned_publish": True,
            "rollback": True,
            "manual_import": True,
            "hash_manifest": MARKER_NAME,
            "incomplete_marker": INCOMPLETE_NAME,
            "remote_expected_hashes": True,
        },
        "acquisition": {
            "root": str(QUALITY_MODELS_ROOT),
            "reservations": bridge_acquisition.reservation_status(),
            "storage": storage,
        },
        "models": models,
    }


def quality_status_fast() -> dict:
    """Non-blocking status for startup endpoints; use quality_status for detail."""
    return {
        "status": "not_checked",
        "ready": False,
        "models_dir": str(MODELS_DIR),
        "runtime": {
            "onnxruntime_available": False,
            "execution_providers": [],
            "not_checked": True,
        },
        "policy": {
            "bundled": False,
            "download_on_demand": True,
            "implicit_render_download": False,
            "explicit_confirmation_required": True,
            "cache_scope": "app-local",
            "persistence_scope": "data-dir",
            "transport": "pinned-direct-files",
            "versioned_publish": True,
            "rollback": True,
            "manual_import": True,
            "hash_manifest": MARKER_NAME,
            "incomplete_marker": INCOMPLETE_NAME,
            "remote_expected_hashes": True,
        },
        "acquisition": {
            "root": str(QUALITY_MODELS_ROOT),
            "reservations": {"status": "not_checked"},
            "storage": {"status": "not_checked"},
        },
        "models": list_models_fast(),
        "detection_pending": True,
    }


def get_model(model_id: str) -> dict | None:
    for item in list_models():
        if item["id"] == model_id:
            return item
    return None


def download_model(model_id: str, *, source_path: str | Path | None = None) -> dict:
    if model_id == "all":
        if source_path:
            raise ValueError("manual source_path cannot be combined with model=all")
        results = [download_model(mid) for mid in MODEL_REGISTRY]
        return {"ok": all(r.get("ok") for r in results), "models": results}
    meta = MODEL_REGISTRY.get(model_id)
    if not meta:
        raise ValueError(f"unknown model: {model_id}")
    revision = str(meta.get("revision") or "").strip()
    file_specs = [
        bridge_acquisition.FileSpec.from_mapping(raw)
        for raw in (meta.get("files") or [])
    ]
    if not revision or not file_specs:
        raise RuntimeError(f"model {model_id} has no pinned revision/file manifest")
    expected_total = sum(item.bytes for item in file_specs)
    if expected_total != int(meta.get("expected_bytes") or -1):
        raise RuntimeError(f"model {model_id} registry expected_bytes does not match file manifest")
    max_install = int(meta.get("max_install_bytes") or expected_total)
    if max_install < expected_total:
        raise RuntimeError(f"model {model_id} install cap is smaller than declared payload")
    with _download_lock:
        root = _model_asset_root(model_id)
        root.mkdir(parents=True, exist_ok=True)
        cancel_event = threading.Event()
        with bridge_acquisition.asset_lock(
            f"quality-model-{model_id}", revision,
            timeout_seconds=env_int("VME_MODEL_INSTALL_LOCK_TIMEOUT_SECONDS", 7200, 60, 24 * 60 * 60),
            cancel_event=cancel_event,
        ):
            current = get_model(model_id)
            if current and current.get("installed") and str(current.get("active_revision") or "") == revision:
                return {"ok": True, "model": current, "reused_verified_version": True}
            job_token = f"model-{os.getpid()}-{threading.get_ident()}-{int(time.time() * 1000)}"
            staging = root / ".staging" / job_token
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True, exist_ok=False)
            _write_incomplete_marker(staging, model_id, meta)
            manual_root = Path(source_path).expanduser().resolve() if source_path else None
            if manual_root is not None and not manual_root.exists():
                shutil.rmtree(staging, ignore_errors=True)
                raise FileNotFoundError(f"manual model source does not exist: {manual_root}")
            log.info(
                "acquiring pinned model %s revision %s into persistent root %s",
                model_id, revision, root,
            )
            reserve_bytes = max_install + max(16 * 1024 * 1024, expected_total // 10)
            try:
                with bridge_acquisition.reserve_disk(
                    root, reserve_bytes, owner=f"quality-model:{model_id}@{revision}"
                ):
                    for index, spec in enumerate(file_specs):
                        if manual_root is None:
                            override = None
                        elif manual_root.is_dir():
                            override = manual_root / Path(spec.path)
                        elif len(file_specs) == 1:
                            override = manual_root
                        else:
                            raise ValueError("manual source must be a directory for a multi-file model")
                        destination = staging / Path(spec.path)
                        bridge_acquisition.acquire_file(
                            spec,
                            destination,
                            timeout_seconds=env_int(
                                "VME_MODEL_FILE_TIMEOUT_SECONDS", 3600, 30, 24 * 60 * 60
                            ),
                            max_bytes=spec.bytes,
                            source_override=override,
                            owner=f"quality-model:{model_id}:{index}",
                            reserve=False,
                        )
                runtime_validation = _validate_model_runtime(staging, meta, file_specs)
                _write_model_marker(
                    staging,
                    model_id,
                    meta,
                    str(root / "versions" / revision),
                    runtime_validation,
                )
                _clear_incomplete_marker(staging)
                manifest = bridge_acquisition.build_tree_manifest(
                    staging,
                    asset_id=model_id,
                    version=revision,
                    source=str(meta.get("source") or meta.get("repo_id") or ""),
                    license_name=str(meta.get("license") or "unspecified"),
                    compatibility=list(meta.get("compatibility") or []),
                )
                published = bridge_acquisition.publish_version(
                    root, staging, manifest, retain_versions=2
                )
            except Exception:
                shutil.rmtree(staging, ignore_errors=True)
                with _integrity_cache_lock:
                    _integrity_cache.pop(model_id, None)
                raise
            with _integrity_cache_lock:
                _integrity_cache.pop(model_id, None)
            item = get_model(model_id) or {}
            if not item.get("installed"):
                raise RuntimeError("published model failed post-activation verification")
            return {
                "ok": True,
                "model": item,
                "acquisition": {
                    "version": revision,
                    "source_kind": "manual" if manual_root is not None else "pinned-https",
                    "published_path": published.get("version_path"),
                    "rollback_available": bool((published.get("pointer") or {}).get("previous_relative_path")),
                },
            }


def rollback_model(model_id: str) -> dict:
    if model_id not in MODEL_REGISTRY:
        raise ValueError(f"unknown model: {model_id}")
    meta = MODEL_REGISTRY[model_id]
    revision = str(meta.get("revision") or "")
    with bridge_acquisition.asset_lock(
        f"quality-model-{model_id}", revision,
        timeout_seconds=60,
    ):
        result = bridge_acquisition.rollback_active(_model_asset_root(model_id))
        with _integrity_cache_lock:
            _integrity_cache.pop(model_id, None)
        model = get_model(model_id) or {}
        return {"ok": bool(model.get("installed")), "model": model, "rollback": result}


# ── Async model download ────────────────────────────────────────
# download_model() runs a verified multi-MB pinned file acquisition. Run
# it on a daemon thread so the HTTP request handler isn't held for the whole
# operation; the client polls download_status(job_id). Mirrors audiogen
# install_async. (Audit M28)
_dl_jobs: dict[str, dict] = {}
_dl_jobs_lock = threading.RLock()
_dl_futures: dict[str, concurrent.futures.Future] = {}
_dl_cancel_events: dict[str, threading.Event] = {}
_dl_singleflight: dict[str, str] = {}
_DL_HISTORY_LIMIT = env_int("VME_MODEL_JOB_HISTORY", 25, 5, 200)
_DL_HISTORY_TTL_SECONDS = env_int(
    "VME_MODEL_JOB_HISTORY_TTL_SECONDS", 2 * 60 * 60, 60, 30 * 24 * 60 * 60
)
_DL_EXECUTOR = BoundedExecutor(
    f"model-download-{id(_dl_jobs):x}",
    max_workers=env_int("VME_MODEL_DOWNLOAD_JOBS", 1, 1, 2),
    max_queue=env_int("VME_MODEL_DOWNLOAD_QUEUE", 2, 0, 8),
)


def _reap_download_jobs_locked() -> None:
    cutoff = time.time() - _DL_HISTORY_TTL_SECONDS
    terminal = [
        (job_id, job) for job_id, job in _dl_jobs.items()
        if job.get("status") in {"done", "error", "cancelled"}
    ]
    remove = {
        job_id for job_id, job in terminal
        if float(job.get("finished_at") or 0.0) < cutoff
    }
    remaining = [(job_id, job) for job_id, job in terminal if job_id not in remove]
    remaining.sort(key=lambda row: float(row[1].get("finished_at") or 0.0))
    if len(remaining) > _DL_HISTORY_LIMIT:
        remove.update(job_id for job_id, _job in remaining[:-_DL_HISTORY_LIMIT])
    for job_id in remove:
        job = _dl_jobs.pop(job_id, None) or {}
        _dl_cancel_events.pop(job_id, None)
        model = str(job.get("model") or "")
        if _dl_singleflight.get(model) == job_id:
            _dl_singleflight.pop(model, None)
        future = _dl_futures.get(job_id)
        if future is None or future.done():
            _dl_futures.pop(job_id, None)


def download_status(job_id: str) -> dict | None:
    """Snapshot of a background download job, or None if unknown."""
    with _dl_jobs_lock:
        _reap_download_jobs_locked()
        job = _dl_jobs.get(job_id)
        if not job:
            return None
        out = copy.deepcopy(job)
        out["lifecycle"] = standardize_job_snapshot(out)
        return out


def download_model_async(model_id: str, *, source_path: str | Path | None = None) -> str:
    """Start download_model on a daemon thread; return a job_id to poll."""
    import secrets
    if model_id != "all" and model_id not in MODEL_REGISTRY:
        raise ValueError(f"unknown model: {model_id}")
    job_id = secrets.token_hex(6)
    with _dl_jobs_lock:
        _reap_download_jobs_locked()
        existing_id = _dl_singleflight.get(model_id, "")
        existing = _dl_jobs.get(existing_id)
        if existing and existing.get("status") in {"queued", "running", "cancel_requested"}:
            return existing_id
        now = time.time()
        _dl_jobs[job_id] = {"id": job_id, "model": model_id,
                            "source_kind": "manual" if source_path else "pinned-https",
                            "status": "queued", "state": "queued",
                            "result": None, "error": None,
                            "created_at": now, "updated_at": now,
                            "started_at": None,
                            "cancel_requested_at": None,
                            "finished_at": None, "terminal": False}
        cancel_event = threading.Event()
        _dl_cancel_events[job_id] = cancel_event
        _dl_singleflight[model_id] = job_id

    def _runner():
        try:
            with _dl_jobs_lock:
                current = _dl_jobs.get(job_id)
                if not current or current.get("status") == "cancelled":
                    return
                current.update(
                    status="running",
                    state="running",
                    started_at=time.time(),
                    updated_at=time.time(),
                )
            worker = Path(__file__).with_name("bridge_model_worker.py")
            process = run_process(
                [sys.executable, "-B", str(worker)],
                timeout=env_int(
                    "VME_MODEL_DOWNLOAD_TIMEOUT_SECONDS",
                    7200,
                    60,
                    24 * 60 * 60,
                ),
                cancel=cancel_event,
                input_bytes=json.dumps({
                    "model_id": model_id,
                    "source_path": str(source_path or ""),
                }).encode("utf-8"),
                max_input_bytes=64 * 1024,
                max_output_bytes=256 * 1024,
                terminate_grace=0.75,
                owner=f"model-download-worker:{model_id}",
                cwd=Path(__file__).resolve().parent,
                env=os.environ.copy(),
            )
            if process.canceled:
                with _dl_jobs_lock:
                    current = _dl_jobs.get(job_id)
                    if current:
                        current.update(
                            status="cancelled",
                            state="canceled",
                            error="model download cancelled; worker terminated",
                            updated_at=time.time(),
                            finished_at=time.time(),
                            terminal=True,
                        )
                return
            if process.timed_out:
                raise TimeoutError("model download timed out; worker terminated")
            try:
                payload = json.loads(process.stdout)
            except (TypeError, ValueError) as exc:
                raise RuntimeError(
                    f"model download worker returned invalid JSON (rc={process.returncode})"
                ) from exc
            if not isinstance(payload, dict) or not payload.get("ok"):
                detail = payload.get("error") if isinstance(payload, dict) else ""
                raise RuntimeError(
                    str(detail or f"model download worker failed (rc={process.returncode})")
                )
            result = payload.get("result")
            with _dl_jobs_lock:
                current = _dl_jobs.get(job_id)
                if current:
                    current.update(
                        status="done",
                        state="succeeded",
                        result=bounded_payload(result, max_bytes=128 * 1024),
                        updated_at=time.time(),
                        finished_at=time.time(),
                        terminal=True,
                    )
        except Exception as e:
            log.error("model download %s failed: %s", model_id, e)
            with _dl_jobs_lock:
                current = _dl_jobs.get(job_id)
                if current:
                    current.update(
                        status="error",
                        state="timed-out" if isinstance(e, TimeoutError) else "failed",
                        error=str(e)[:4096],
                        updated_at=time.time(),
                        finished_at=time.time(),
                        terminal=True,
                    )
        finally:
            try:
                bridge_acquisition.cleanup_incomplete(
                    QUALITY_MODELS_ROOT,
                    older_than_seconds=0,
                )
            except Exception as cleanup_exc:
                log.debug("model acquisition cleanup failed: %s", cleanup_exc)
            with _dl_jobs_lock:
                _dl_cancel_events.pop(job_id, None)
                if _dl_singleflight.get(model_id) == job_id:
                    _dl_singleflight.pop(model_id, None)
                _reap_download_jobs_locked()

    try:
        future = _DL_EXECUTOR.submit(_runner, owner=f"model-download:{model_id}")
    except AdmissionRejected:
        with _dl_jobs_lock:
            _dl_jobs.pop(job_id, None)
            _dl_cancel_events.pop(job_id, None)
            if _dl_singleflight.get(model_id) == job_id:
                _dl_singleflight.pop(model_id, None)
        raise
    with _dl_jobs_lock:
        _dl_futures[job_id] = future

    def release(_future: concurrent.futures.Future) -> None:
        with _dl_jobs_lock:
            _dl_futures.pop(job_id, None)

    future.add_done_callback(release)
    return job_id


def download_job_metrics() -> dict:
    with _dl_jobs_lock:
        _reap_download_jobs_locked()
        active = sum(1 for job in _dl_jobs.values() if job.get("status") not in {"done", "error", "cancelled"})
        return {
            "retained": len(_dl_jobs),
            "active": active,
            "singleflight_keys": len(_dl_singleflight),
            "cancel_events": len(_dl_cancel_events),
            "futures": len(_dl_futures),
            "history_limit": _DL_HISTORY_LIMIT,
            "history_ttl_seconds": _DL_HISTORY_TTL_SECONDS,
            "executor": _DL_EXECUTOR.metrics(),
        }


def cancel_download_job(job_id: str) -> dict | None:
    """Request cancellation and keep the public state truthful until reaped."""
    with _dl_jobs_lock:
        job = _dl_jobs.get(str(job_id or ""))
        if not job:
            return None
        if job.get("status") in {"done", "error", "cancelled"}:
            out = copy.deepcopy(job)
            out["lifecycle"] = standardize_job_snapshot(out)
            return out
        now = time.time()
        event = _dl_cancel_events.get(job["id"])
        if event:
            event.set()
        future = _dl_futures.get(job["id"])
        if job.get("status") == "queued" and future is not None and future.cancel():
            job.update(
                status="cancelled",
                state="canceled",
                error="model download cancelled before start",
                cancel_requested_at=now,
                updated_at=now,
                finished_at=now,
                terminal=True,
            )
            _dl_cancel_events.pop(job["id"], None)
            model = str(job.get("model") or "")
            if _dl_singleflight.get(model) == job["id"]:
                _dl_singleflight.pop(model, None)
        else:
            job.update(
                status="cancel_requested",
                state="cancel-requested",
                cancel_requested_at=job.get("cancel_requested_at") or now,
                updated_at=now,
            )
        out = copy.deepcopy(job)
        out["lifecycle"] = standardize_job_snapshot(out)
        return out


def shutdown_download_jobs(timeout: float = 3.0) -> dict:
    _DL_EXECUTOR.close_admission()
    with _dl_jobs_lock:
        rows = list(_dl_futures.items())
        for event in _dl_cancel_events.values():
            event.set()
    queued = 0
    for job_id, future in rows:
        if future.cancel():
            queued += 1
            with _dl_jobs_lock:
                job = _dl_jobs.get(job_id)
                if job:
                    job.update(
                        status="cancelled",
                        state="canceled",
                        error="application shutdown",
                        cancel_requested_at=job.get("cancel_requested_at") or time.time(),
                        updated_at=time.time(),
                        finished_at=time.time(),
                        terminal=True,
                    )
                    _dl_cancel_events.pop(job_id, None)
                    model = str(job.get("model") or "")
                    if _dl_singleflight.get(model) == job_id:
                        _dl_singleflight.pop(model, None)
        else:
            with _dl_jobs_lock:
                job = _dl_jobs.get(job_id)
                if job and job.get("status") not in {"done", "error", "cancelled"}:
                    job.update(
                        status="cancel_requested",
                        state="cancel-requested",
                        cancel_requested_at=job.get("cancel_requested_at") or time.time(),
                        updated_at=time.time(),
                    )
    _DL_EXECUTOR.shutdown(wait=False, cancel_futures=True)
    deadline = time.monotonic() + max(0.1, float(timeout))
    while time.monotonic() < deadline:
        with _dl_jobs_lock:
            remaining = sum(1 for future in _dl_futures.values() if not future.done())
        if not remaining:
            break
        time.sleep(0.025)
    with _dl_jobs_lock:
        remaining = sum(1 for future in _dl_futures.values() if not future.done())
    return {"queued_canceled": queued, "remaining": remaining}


def _needs_upscale(clips: list[dict], probed: list[dict], out_w: int, out_h: int) -> bool:
    out_pixels = max(1, int(out_w) * int(out_h))
    for clip, probe in zip(clips, probed):
        if str(clip.get("type", "video")).lower() in {"audio", "text"}:
            continue
        src_w = int(probe.get("width") or 0)
        src_h = int(probe.get("height") or 0)
        if src_w > 0 and src_h > 0 and out_pixels > src_w * src_h * 1.08:
            return True
    return False


def _needs_fps(clips: list[dict], probed: list[dict], out_fps: int) -> bool:
    for clip, probe in zip(clips, probed):
        if str(clip.get("type", "video")).lower() in {"audio", "text"}:
            continue
        src_fps = float(probe.get("fps") or 0.0)
        if src_fps > 0 and out_fps > src_fps + 0.5:
            return True
    return False


def prepare_quality_assets(clips: list[dict], probed: list[dict], output: dict,
                           out_w: int, out_h: int, out_fps: int) -> dict:
    """Plan only already-verified models; this function never acquires bytes."""
    scale_quality = str(output.get("scale_quality", "auto") or "auto").lower()
    fps_mode = str(output.get("fps_interpolation", "auto") or "auto").lower()
    plan = {
        "upscale_needed": _needs_upscale(clips, probed, out_w, out_h),
        "fps_needed": _needs_fps(clips, probed, out_fps),
        "scale_method": "none",
        "fps_method": "none",
        "models": [],
        "errors": [],
    }
    if plan["upscale_needed"]:
        plan["scale_method"] = "ffmpeg_bicubic" if scale_quality == "fast" else "ffmpeg_lanczos"
    if plan["fps_needed"]:
        plan["fps_method"] = "ffmpeg_fps" if fps_mode == "off" else "ffmpeg_minterpolate"
    requests: list[tuple[str, str]] = []
    if plan["upscale_needed"] and scale_quality in {"auto", "ai"}:
        requests.append(("upscale", str(output.get("upscale_model") or "realesrgan-x4plus-onnx")))
    if plan["fps_needed"] and fps_mode in {"auto", "rife"}:
        requests.append(("fps", str(output.get("rife_model") or "rife-fp32-onnx")))
    for role, model_id in dict.fromkeys(requests):
        if model_id == "auto":
            model_id = "realesrgan-x4plus-onnx" if role == "upscale" else "rife-fp32-onnx"
        try:
            existing = get_model(model_id)
            if existing and existing.get("installed"):
                if existing.get("task") == "upscale" and plan["upscale_needed"]:
                    plan["scale_model"] = existing["id"]
                    plan["scale_runtime_available"] = bool(existing.get("runtime_available"))
                if existing.get("task") == "fps" and plan["fps_needed"]:
                    plan["fps_model"] = existing["id"]
                    plan["fps_runtime_available"] = bool(existing.get("runtime_available"))
                plan["models"].append(existing)
            elif existing:
                plan.setdefault("missing_models", []).append({
                    "id": model_id,
                    "availability": existing.get("availability", "missing"),
                    "install_required": True,
                })
        except Exception as e:
            log.warning("model prepare failed for %s: %s", model_id, e)
            plan["errors"].append(f"{model_id}: {e}")
    return plan
