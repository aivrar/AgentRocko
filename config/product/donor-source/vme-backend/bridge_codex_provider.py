"""Optional OpenAI Codex SDK provider adapter.

This module is intentionally isolated from the normal HTTP provider code. The
`openai-codex` package is optional for the portable app, so imports happen only
inside helper functions and all missing-dependency cases return structured
provider results instead of raising during bridge startup.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import importlib.metadata
import json
import os
import re
import shutil
import stat
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

import bridge_llm_settings
import bridge_acquisition
from bridge_core import DATA_DIR, SCRIPT_DIR, log
from bridge_reliability import (
    AdmissionRejected,
    BoundedExecutor,
    bounded_payload,
    env_int,
    run_process,
    standardize_job_snapshot,
)


PROVIDER_ID = "codex_sdk"
SDK_MODULE = "openai_codex"
SDK_PACKAGE = "openai-codex"
SDK_DOC_URL = "https://developers.openai.com/codex/sdk"
MAX_CODEX_INPUT_CHARS = 120_000
MAX_STRUCTURED_RETRIES = 2
_RUNTIME_CACHE: dict[str, dict[str, Any]] = {}
_INSTALL_LOCK = threading.RLock()
_INSTALL_JOBS: dict[str, dict[str, Any]] = {}
_LATEST_INSTALL_JOB_ID = ""
_INSTALL_FUTURES: dict[str, Any] = {}
_INSTALL_CANCEL_EVENTS: dict[str, threading.Event] = {}
_INSTALL_SINGLEFLIGHT: dict[str, str] = {}
_INSTALL_HISTORY_LIMIT = env_int("VME_CODEX_INSTALL_HISTORY", 25, 5, 200)
_INSTALL_HISTORY_TTL_SECONDS = env_int(
    "VME_CODEX_INSTALL_HISTORY_TTL_SECONDS", 2 * 60 * 60, 60, 30 * 24 * 60 * 60
)
_INSTALL_EXECUTOR = BoundedExecutor(
    f"codex-install-{id(_INSTALL_JOBS):x}",
    max_workers=1,
    max_queue=1,
)
_THREAD_STATE_LOCK = threading.RLock()
_THREAD_STATE_PATH = DATA_DIR / "state" / "codex_threads.json"
_MAX_PERSISTED_THREADS = 128
_SHIPPED_CODEX_CATALOG = Path(__file__).resolve().parent / "contracts" / "codex_sdk_wheel_catalog.json"
_MANUAL_CODEX_CATALOG = DATA_DIR / "extensions" / "imports" / "codex-sdk" / "catalog.json"
CODEX_HOME = DATA_DIR / "extensions" / "codex-sdk" / "home"
CODEX_RUN_DIR = DATA_DIR / "run" / "codex-sdk"
CODEX_CONFIG = CODEX_HOME / "config.toml"
MANAGED_CODEX_CONFIG = (
    "# Managed by Video Maker Editor. Authentication remains in this E-local profile.\n"
    'cli_auth_credentials_store = "file"\n'
)


def _canonical_package_name(value: Any) -> str:
    """Return the normalized distribution name used by Python packaging."""
    return re.sub(r"[-_.]+", "-", str(value or "").strip()).lower()


def _wheel_identity(archive: zipfile.ZipFile) -> tuple[str, str]:
    """Read the distribution identity from one wheel without executing it."""
    metadata_rows = [
        item for item in archive.infolist()
        if not item.is_dir() and item.filename.endswith(".dist-info/METADATA")
    ]
    if len(metadata_rows) != 1:
        raise RuntimeError("wheel must contain exactly one dist-info/METADATA file")
    info = metadata_rows[0]
    if info.file_size > 2 * 1024 * 1024:
        raise RuntimeError("wheel METADATA exceeds the 2 MiB safety cap")
    try:
        raw = archive.read(info).decode("utf-8")
    except (KeyError, UnicodeError, zipfile.BadZipFile) as exc:
        raise RuntimeError("wheel METADATA is unreadable") from exc
    name = ""
    version = ""
    for line in raw.splitlines():
        if not name and line.lower().startswith("name:"):
            name = line.split(":", 1)[1].strip()
        elif not version and line.lower().startswith("version:"):
            version = line.split(":", 1)[1].strip()
        if name and version:
            break
    if not name or not version:
        raise RuntimeError("wheel METADATA is missing Name or Version")
    return name, version


def _safe_wheel_destination(root: Path, member_name: str) -> Path:
    """Map a wheel member to an install target while blocking path tricks."""
    if not member_name or "\\" in member_name or "\x00" in member_name:
        raise RuntimeError("wheel contains an invalid member path")
    if member_name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", member_name):
        raise RuntimeError("wheel contains an absolute member path")
    parts = member_name.rstrip("/").split("/")
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise RuntimeError("wheel contains a non-canonical member path")

    # PEP 427 relocates these two schemes directly into site-packages. Codex's
    # approved wheels currently do not use .data, but handling the importable
    # schemes keeps the installer correct without installing scripts elsewhere.
    data_index = next((idx for idx, part in enumerate(parts) if part.endswith(".data")), -1)
    if data_index >= 0:
        if data_index != 0 or len(parts) < 3 or parts[1] not in {"purelib", "platlib"}:
            raise RuntimeError("wheel uses an unsupported .data installation scheme")
        parts = parts[2:]
    if not parts or parts[0] in {".wheelhouse", ".staging"}:
        raise RuntimeError("wheel member collides with installer-owned paths")
    candidate = root.joinpath(*parts).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise RuntimeError("wheel member escapes the installation root") from exc
    return candidate


def _install_hashed_wheels(
    wheelhouse: Path,
    files: list[bridge_acquisition.FileSpec],
    packages: list[str],
    destination: Path,
    *,
    max_install_bytes: int,
    cancel_event: threading.Event,
) -> list[dict[str, Any]]:
    """Install an already hash-verified wheel set without requiring pip.

    The packaged Python runtime intentionally omits pip. The surrounding
    acquisition layer verifies every wheel's SHA-256 and size; this routine
    additionally validates distribution identities, archive paths, entry types,
    expansion limits, CRCs, and cross-wheel file collisions before publication.
    """
    locked: dict[str, str] = {}
    for package in packages:
        name, separator, version = str(package).partition("==")
        canonical = _canonical_package_name(name)
        if not separator or not canonical or not version or canonical in locked:
            raise RuntimeError("Codex SDK lock contains an invalid package row")
        locked[canonical] = version

    seen_packages: set[str] = set()
    installed_paths: set[Path] = set()
    records: list[dict[str, Any]] = []
    expanded_total = 0
    entry_total = 0
    destination = destination.resolve()

    for file_spec in files:
        if cancel_event.is_set():
            raise bridge_acquisition.AcquisitionCancelled("Codex SDK install cancelled")
        wheel_path = (wheelhouse / file_spec.path).resolve()
        try:
            wheel_path.relative_to(wheelhouse.resolve())
        except ValueError as exc:
            raise RuntimeError("wheel manifest path escapes its wheelhouse") from exc
        if wheel_path.suffix.lower() != ".whl" or not wheel_path.is_file():
            raise RuntimeError(f"approved wheel is missing: {file_spec.path}")
        try:
            archive = zipfile.ZipFile(wheel_path, "r")
        except (OSError, zipfile.BadZipFile) as exc:
            raise RuntimeError(f"approved wheel is not a valid ZIP archive: {file_spec.path}") from exc
        with archive:
            name, version = _wheel_identity(archive)
            canonical = _canonical_package_name(name)
            if canonical not in locked or locked[canonical] != version:
                raise RuntimeError(f"wheel identity is not present in the approved lock: {name}=={version}")
            if canonical in seen_packages:
                raise RuntimeError(f"duplicate wheel distribution in bundle: {name}")
            seen_packages.add(canonical)

            entries = archive.infolist()
            entry_total += len(entries)
            if entry_total > 100_000:
                raise RuntimeError("wheel bundle exceeds the archive-entry safety cap")
            wheel_expanded = sum(max(0, int(item.file_size)) for item in entries if not item.is_dir())
            expanded_total += wheel_expanded
            if expanded_total > max_install_bytes:
                raise RuntimeError(
                    f"Codex SDK wheel expansion exceeds its {max_install_bytes}-byte catalog cap"
                )

            extracted = 0
            for info in entries:
                if cancel_event.is_set():
                    raise bridge_acquisition.AcquisitionCancelled("Codex SDK install cancelled")
                if info.flag_bits & 0x1:
                    raise RuntimeError("encrypted wheel members are not supported")
                unix_mode = (int(info.external_attr) >> 16) & 0xFFFF
                file_type = stat.S_IFMT(unix_mode)
                if stat.S_ISLNK(unix_mode) or file_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
                    raise RuntimeError("wheel contains a link or unsupported special file")
                target_path = _safe_wheel_destination(destination, info.filename)
                if info.is_dir():
                    target_path.mkdir(parents=True, exist_ok=True)
                    continue
                if target_path in installed_paths or target_path.exists():
                    raise RuntimeError(f"wheel bundle contains a file collision: {target_path.name}")
                target_path.parent.mkdir(parents=True, exist_ok=True)
                part_path = target_path.with_name(target_path.name + ".vme-part-" + uuid.uuid4().hex[:8])
                written = 0
                try:
                    with archive.open(info, "r") as source, part_path.open("xb") as output:
                        while True:
                            if cancel_event.is_set():
                                raise bridge_acquisition.AcquisitionCancelled("Codex SDK install cancelled")
                            block = source.read(1024 * 1024)
                            if not block:
                                break
                            written += len(block)
                            if written > info.file_size or extracted + written > wheel_expanded:
                                raise RuntimeError("wheel member expanded beyond its declared size")
                            output.write(block)
                    if written != info.file_size:
                        raise RuntimeError("wheel member size did not match its ZIP declaration")
                    os.replace(part_path, target_path)
                finally:
                    part_path.unlink(missing_ok=True)
                installed_paths.add(target_path)
                extracted += written
            records.append({
                "distribution": name,
                "version": version,
                "wheel": file_spec.path,
                "wheel_sha256": file_spec.sha256,
                "wheel_bytes": file_spec.bytes,
                "expanded_bytes": wheel_expanded,
            })

    if seen_packages != set(locked):
        missing = sorted(set(locked) - seen_packages)
        raise RuntimeError("approved wheel bundle is incomplete: " + ", ".join(missing))
    record_path = destination / ".vme-wheel-install.json"
    record_path.write_text(
        json.dumps({
            "schema": "vme.offline-wheel-install.v1",
            "installer": "internal-hash-verified-wheel-extractor",
            "network_used": False,
            "packages": records,
            "expanded_bytes": expanded_total,
        }, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return records


def _codex_extension_root() -> Path:
    return DATA_DIR / "extensions" / "codex-sdk"


def _set_active_extension_path(candidate: Path) -> str:
    global _ACTIVE_EXTENSION_PATH
    candidate = candidate.resolve()
    versions = (_codex_extension_root() / "versions").resolve()
    retained: list[str] = []
    for entry in sys.path:
        try:
            Path(entry).resolve().relative_to(versions)
        except (OSError, ValueError):
            retained.append(entry)
    value = str(candidate)
    sys.path[:] = [value, *retained]
    importlib.invalidate_caches()
    _ACTIVE_EXTENSION_PATH = value
    return value


def _activate_published_extension() -> str:
    try:
        state = bridge_acquisition.read_active(_codex_extension_root())
        if not state.get("ok"):
            return ""
        candidate = Path(str(state.get("path") or "")).resolve()
        manifest = state.get("manifest") or {}
        if str(manifest.get("asset_id") or "") != "codex-sdk":
            return ""
        return _set_active_extension_path(candidate)
    except (OSError, ValueError, TypeError):
        return ""


_ACTIVE_EXTENSION_PATH = _activate_published_extension()


class CodexProviderError(RuntimeError):
    """Raised only inside this adapter; public routes return JSON errors."""


def _safe_text(value: Any, default: str = "", limit: int = 1000) -> str:
    text = str(value if value is not None else default).strip()
    if not text:
        text = default
    return text[:limit]


def _safe_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _fingerprint(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _thread_state() -> dict[str, Any]:
    with _THREAD_STATE_LOCK:
        try:
            raw = json.loads(_THREAD_STATE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raw = {}
        threads = raw.get("threads") if isinstance(raw, dict) else {}
        return {
            "schema": "vme.codex.threads",
            "version": 1,
            "threads": copy.deepcopy(threads) if isinstance(threads, dict) else {},
        }


def _write_thread_state(state: dict[str, Any]) -> None:
    with _THREAD_STATE_LOCK:
        _THREAD_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _THREAD_STATE_PATH.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(tmp, _THREAD_STATE_PATH)


def _thread_scope_key(profile: dict[str, Any], options: dict[str, Any] | None) -> str:
    source = options if isinstance(options, dict) else {}
    params = profile.get("params") if isinstance(profile.get("params"), dict) else {}
    scope = _safe_text(
        source.get("thread_scope") or source.get("project_key") or source.get("project_id"),
        "",
        500,
    )
    cwd = _safe_text(source.get("cwd") or profile.get("cwd") or params.get("cwd"), "", 500)
    if not scope:
        scope = cwd or "default"
    return _fingerprint({
        "provider": PROVIDER_ID,
        "model": _safe_text(source.get("model") or profile.get("model"), "", 160),
        "cwd": cwd.lower(),
        "scope": scope,
    })


def _stored_thread_id(scope_key: str) -> str:
    record = (_thread_state().get("threads") or {}).get(scope_key)
    return _safe_text(record.get("thread_id"), "", 200) if isinstance(record, dict) else ""


def _remember_thread(scope_key: str, thread_id: str) -> None:
    safe_id = _safe_text(thread_id, "", 200)
    if not scope_key or not safe_id:
        return
    with _THREAD_STATE_LOCK:
        state = _thread_state()
        threads = state.setdefault("threads", {})
        threads[scope_key] = {"thread_id": safe_id, "updated_at": int(time.time())}
        if len(threads) > _MAX_PERSISTED_THREADS:
            oldest = sorted(
                threads,
                key=lambda key: int((threads.get(key) or {}).get("updated_at") or 0),
            )[:len(threads) - _MAX_PERSISTED_THREADS]
            for key in oldest:
                threads.pop(key, None)
        _write_thread_state(state)


def _redact_secret(value: Any) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "***"
    return text[:4] + "..." + text[-4:]


def _redact_text(text: Any, secrets: list[str] | tuple[str, ...] = ()) -> str:
    out = str(text or "")
    for secret in secrets:
        value = str(secret or "")
        if value:
            out = out.replace(value, "***")
    return out


def _tail(text: Any, limit: int = 4000) -> str:
    value = str(text or "")
    return value[-limit:]


def _credential_from_ref(profile: dict[str, Any]) -> str:
    ref = str((profile or {}).get("credential_ref") or "").strip()
    if not ref.lower().startswith("env:"):
        return ""
    name = ref[4:].strip()
    if not name or len(name) > 80 or not all(ch.isalnum() or ch == "_" for ch in name):
        return ""
    return str(os.environ.get(name) or "")


def _credential_value(profile: dict[str, Any], api_key: str | None) -> str:
    key = str(api_key or "").strip()
    return key if key else _credential_from_ref(profile)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _managed_codex_path(path: Path) -> Path:
    resolved = path.resolve()
    if not _inside(resolved, Path(DATA_DIR)):
        raise CodexProviderError("Codex mutable paths must stay inside the portable app data directory")
    return resolved


def _safe_codex_cwd(value: Any = "") -> Path:
    requested = _safe_text(value, "", 500)
    candidate = Path(requested).expanduser() if requested else Path(SCRIPT_DIR)
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise CodexProviderError(f"invalid Codex working directory: {exc}") from exc
    if not resolved.is_dir():
        raise CodexProviderError("Codex working directory does not exist")
    if not any(_inside(resolved, root) for root in (Path(SCRIPT_DIR), Path(DATA_DIR))):
        raise CodexProviderError("Codex working directory must stay inside the E-local app or data directory")
    return resolved


def _portable_codex_env() -> dict[str, str]:
    """Build a minimal child environment with every mutable path on E."""
    paths = [
        CODEX_HOME,
        CODEX_RUN_DIR,
        CODEX_HOME / "local-app-data",
        CODEX_HOME / "app-data",
        CODEX_HOME / "xdg-config",
        CODEX_HOME / "xdg-cache",
        CODEX_HOME / "xdg-data",
        CODEX_HOME / "python-bytecode",
    ]
    for path in paths:
        _managed_codex_path(path).mkdir(parents=True, exist_ok=True)
    config_tmp = _managed_codex_path(
        CODEX_HOME / f".config.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    config_tmp.unlink(missing_ok=True)
    config_tmp.write_text(MANAGED_CODEX_CONFIG, encoding="utf-8")
    os.replace(config_tmp, _managed_codex_path(CODEX_CONFIG))

    passthrough = (
        "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "OS",
        "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL",
        "PROCESSOR_REVISION", "NUMBER_OF_PROCESSORS", "LANG", "LC_ALL", "TZ",
        "VME_PORTABLE_ROOT", "VME_DATA_DIR", "VME_CACHE_DIR", "VME_PROJECTS_DIR",
        "VME_EXPORTS_DIR", "VME_LOG_DIR", "VME_PYDEPS_ROOT", "VME_PYTHON",
    )
    env = {name: str(os.environ[name]) for name in passthrough if os.environ.get(name)}
    home = str(CODEX_HOME.resolve())
    run_dir = str(CODEX_RUN_DIR.resolve())
    system_root_raw = env.get("SystemRoot") or env.get("WINDIR") or ""
    search: list[Path] = []
    if system_root_raw:
        system_root = Path(system_root_raw)
        search.extend([system_root / "System32", system_root])
    env.update({
        "CODEX_HOME": home,
        "HOME": home,
        "USERPROFILE": home,
        "LOCALAPPDATA": str((CODEX_HOME / "local-app-data").resolve()),
        "APPDATA": str((CODEX_HOME / "app-data").resolve()),
        "TEMP": run_dir,
        "TMP": run_dir,
        "TMPDIR": run_dir,
        "XDG_CONFIG_HOME": str((CODEX_HOME / "xdg-config").resolve()),
        "XDG_CACHE_HOME": str((CODEX_HOME / "xdg-cache").resolve()),
        "XDG_DATA_HOME": str((CODEX_HOME / "xdg-data").resolve()),
        "PYTHONPYCACHEPREFIX": str((CODEX_HOME / "python-bytecode").resolve()),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PATH": os.pathsep.join(str(path.resolve()) for path in search),
        "NO_COLOR": "1",
        "RUST_LOG": "off",
    })
    drive, tail = os.path.splitdrive(home)
    if drive:
        env["HOMEDRIVE"] = drive
        env["HOMEPATH"] = tail or "\\"
    # Never inherit API keys, bridge tokens, or provider-specific credentials.
    for name in tuple(env):
        if name.endswith("_API_KEY") or "TOKEN" in name or "SECRET" in name:
            env.pop(name, None)
    return env


def _dependency_status() -> dict[str, Any]:
    active_state = bridge_acquisition.read_active(_codex_extension_root())
    active_manifest = active_state.get("manifest") or {}
    active_path: Path | None = None
    if active_state.get("ok") and str(active_manifest.get("asset_id") or "") == "codex-sdk":
        try:
            active_path = Path(str(active_state.get("path") or "")).resolve()
            if str(active_path) != _ACTIVE_EXTENSION_PATH:
                _set_active_extension_path(active_path)
        except (OSError, ValueError, TypeError):
            active_path = None
    try:
        spec = importlib.util.find_spec(SDK_MODULE)
    except Exception as exc:
        return {
            "installed": False,
            "module": SDK_MODULE,
            "package": SDK_PACKAGE,
            "state": "missing_dependency",
            "error": _safe_text(exc, "openai-codex is not installed", 500),
            "install_hint": (
                "No approved Codex SDK Python wheel bundle is installed. "
                "Use the optional-asset catalog/manual import flow; live pip resolution is disabled."
            ),
            "doc_url": SDK_DOC_URL,
        }
    locations: list[Path] = []
    if spec is not None:
        if spec.origin and spec.origin not in {"built-in", "frozen"}:
            locations.append(Path(spec.origin))
        if spec.submodule_search_locations:
            locations.extend(Path(item) for item in spec.submodule_search_locations)
    managed = bool(active_path and locations)
    if managed:
        for location in locations:
            try:
                location.resolve().relative_to(active_path)
            except (OSError, ValueError):
                managed = False
                break
    if spec is None or not managed:
        ignored_origin = str(locations[0]) if locations else ""
        state = "unmanaged_dependency_ignored" if ignored_origin else "missing_dependency"
        return {
            "installed": False,
            "module": SDK_MODULE,
            "package": SDK_PACKAGE,
            "state": state,
            "error": (
                "openai-codex is not installed as a verified persistent extension"
                if not ignored_origin
                else "an unmanaged openai-codex import was ignored; install a verified persistent extension"
            ),
            "ignored_origin": ignored_origin,
            "install_hint": (
                "Use the optional-asset catalog/manual wheelhouse flow; "
                "live pip resolution and immutable-runtime packages are not accepted."
            ),
            "doc_url": SDK_DOC_URL,
        }
    version = _safe_text(active_manifest.get("version"), "", 80)
    return {
        "installed": True,
        "module": SDK_MODULE,
        "package": SDK_PACKAGE,
        "version": version,
        "state": "installed",
        "origin": str(locations[0]),
        "managed_root": str(active_path),
        "acquisition_verified": True,
        "doc_url": SDK_DOC_URL,
    }


def dependency_status() -> dict[str, Any]:
    status = copy.deepcopy(_dependency_status())
    status.update({
        "home": str(CODEX_HOME),
        "home_inside_data_dir": _inside(CODEX_HOME, Path(DATA_DIR)),
        "credentials_store": "file",
        "environment_isolated": True,
    })
    return status


def _sdk_module_or_error():
    status = _dependency_status()
    if not status.get("installed"):
        raise CodexProviderError(status.get("error") or "openai-codex is not installed")
    return importlib.import_module(SDK_MODULE)


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return copy.deepcopy(value)
    if hasattr(value, "model_dump"):
        try:
            data = value.model_dump(mode="json")
            return data if isinstance(data, dict) else {}
        except TypeError:
            try:
                data = value.model_dump()
                return data if isinstance(data, dict) else {}
            except Exception:
                pass
        except Exception:
            pass
    if hasattr(value, "dict"):
        try:
            data = value.dict()
            return data if isinstance(data, dict) else {}
        except Exception:
            pass
    if hasattr(value, "__dict__"):
        return {
            key: copy.deepcopy(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return {}


def _get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _normalize_model_entry(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        model_id = raw.strip()
        raw_dict: dict[str, Any] = {"id": model_id}
    else:
        raw_dict = _as_dict(raw)
        model_id = str(
            raw_dict.get("id")
            or raw_dict.get("name")
            or raw_dict.get("model")
            or _get(raw, "id", "")
            or _get(raw, "name", "")
        ).strip()
    if not model_id:
        return None
    return {
        "id": model_id,
        "name": str(raw_dict.get("name") or model_id),
        "provider": PROVIDER_ID,
        "context_length": raw_dict.get("context_length") or raw_dict.get("context") or raw_dict.get("max_context_length"),
        "supported_parameters": raw_dict.get("supported_parameters") if isinstance(raw_dict.get("supported_parameters"), list) else [],
        "input_modalities": raw_dict.get("input_modalities") if isinstance(raw_dict.get("input_modalities"), list) else ["text"],
        "output_modalities": raw_dict.get("output_modalities") if isinstance(raw_dict.get("output_modalities"), list) else ["text"],
        "description": str(raw_dict.get("description") or "")[:1000],
        "raw": raw_dict,
    }


def _normalize_models(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        source = raw.get("data") or raw.get("models") or raw.get("items")
    elif hasattr(raw, "data"):
        source = getattr(raw, "data")
    elif hasattr(raw, "models"):
        source = getattr(raw, "models")
    else:
        source = raw
    if source is None:
        source = []
    if not isinstance(source, list):
        try:
            source = list(source)
        except TypeError:
            source = []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in source:
        model = _normalize_model_entry(item)
        if not model or model["id"] in seen:
            continue
        seen.add(model["id"])
        out.append(model)
    return out


def _enum_attr(enum_obj: Any, value: str, fallback: str) -> Any:
    if enum_obj is None:
        return value or fallback
    selected = str(value or fallback).strip()
    candidates = [
        selected,
        selected.lower(),
        selected.upper(),
        selected.replace("_", "-"),
        selected.replace("_", ""),
    ]
    for name in candidates:
        if hasattr(enum_obj, name):
            return getattr(enum_obj, name)
    try:
        return enum_obj(selected)
    except Exception:
        return selected or fallback


def _client_kwargs(module: Any, profile: dict[str, Any]) -> dict[str, Any]:
    codex_bin = _safe_text(profile.get("codex_bin"), "", 500)
    config_type = getattr(module, "CodexConfig", None)
    if config_type is None:
        return {}
    resolved_bin = ""
    if codex_bin:
        try:
            candidate = Path(codex_bin).expanduser().resolve(strict=True)
        except OSError as exc:
            raise CodexProviderError(f"configured Codex binary is unavailable: {exc}") from exc
        if not candidate.is_file() or not any(
            _inside(candidate, root) for root in (Path(SCRIPT_DIR), Path(DATA_DIR))
        ):
            raise CodexProviderError("Codex binary must be inside the E-local app or data directory")
        resolved_bin = str(candidate)
    kwargs: dict[str, Any] = {
        "cwd": str(_safe_codex_cwd(profile.get("cwd"))),
        "env": _portable_codex_env(),
        "config_overrides": ('cli_auth_credentials_store="file"',),
    }
    if resolved_bin:
        kwargs["codex_bin"] = resolved_bin
    return {"config": config_type(**kwargs)}


def _thread_kwargs(module: Any, profile: dict[str, Any], options: dict[str, Any] | None) -> dict[str, Any]:
    source = options if isinstance(options, dict) else {}
    params = profile.get("params") if isinstance(profile.get("params"), dict) else {}
    model = _safe_text(source.get("model") or profile.get("model"), "", 160)
    cwd = _safe_text(source.get("cwd") or profile.get("cwd") or params.get("cwd"), "", 500)
    sandbox_name = _safe_text(source.get("sandbox") or profile.get("sandbox"), "read_only", 80)
    kwargs: dict[str, Any] = {}
    if model:
        kwargs["model"] = model
    sandbox = _enum_attr(getattr(module, "Sandbox", None), sandbox_name, "read_only")
    if sandbox:
        kwargs["sandbox"] = sandbox
    kwargs["cwd"] = str(_safe_codex_cwd(cwd))
    return kwargs


def _run_kwargs(module: Any, profile: dict[str, Any], options: dict[str, Any] | None,
                output_schema: dict[str, Any] | None = None) -> dict[str, Any]:
    source = options if isinstance(options, dict) else {}
    params = profile.get("params") if isinstance(profile.get("params"), dict) else {}
    kwargs: dict[str, Any] = {}
    sandbox_name = _safe_text(source.get("sandbox") or profile.get("sandbox"), "read_only", 80)
    approval_name = _safe_text(source.get("approval_mode") or profile.get("approval_mode"), "auto_review", 80)
    sandbox = _enum_attr(getattr(module, "Sandbox", None), sandbox_name, "read_only")
    approval = _enum_attr(getattr(module, "ApprovalMode", None), approval_name, "auto_review")
    if sandbox:
        kwargs["sandbox"] = sandbox
    if approval:
        kwargs["approval_mode"] = approval
    for key in ("effort", "service_tier", "personality", "summary"):
        value = source.get(key, params.get(key))
        if value not in (None, ""):
            kwargs[key] = value
    if output_schema:
        kwargs["output_schema"] = output_schema
    return kwargs


def _messages_to_input(messages: list[dict[str, Any]] | None, *, prompt: str | None = None) -> str:
    source: list[Any]
    if isinstance(messages, list):
        source = messages
    elif prompt is not None:
        source = [{"role": "user", "content": prompt}]
    else:
        source = []
    chunks: list[str] = []
    for item in source[:64]:
        if isinstance(item, dict):
            role = _safe_text(item.get("role"), "user", 40).lower()
            content = item.get("content")
        else:
            role = "user"
            content = item
        if isinstance(content, list):
            parts = []
            for part in content[:32]:
                if isinstance(part, dict) and part.get("type") == "text":
                    parts.append(str(part.get("text") or ""))
                elif isinstance(part, str):
                    parts.append(part)
            text = "\n".join(parts)
        else:
            text = str(content if content is not None else "")
        text = text.strip()
        if not text:
            continue
        if role not in {"system", "user", "assistant", "tool"}:
            role = "user"
        chunks.append(f"{role.upper()}:\n{text}")
    return "\n\n".join(chunks)[:MAX_CODEX_INPUT_CHARS]


def _result_text(result: Any) -> str:
    value = _get(result, "final_response", None)
    if value is not None:
        return str(value)
    value = _get(result, "text", None)
    if value is not None:
        return str(value)
    data = _as_dict(result)
    for key in ("final_response", "response", "content", "message"):
        if data.get(key) is not None:
            return str(data.get(key))
    return ""


def _usage(result: Any) -> dict[str, Any]:
    usage = _get(result, "usage", None)
    if isinstance(usage, dict):
        return copy.deepcopy(usage)
    return _as_dict(usage)


def _maybe_login(client: Any, profile: dict[str, Any], api_key: str | None) -> tuple[bool, list[str]]:
    warnings: list[str] = []
    key = _credential_value(profile, api_key)
    if not key:
        return False, warnings
    params = profile.get("params") if isinstance(profile.get("params"), dict) else {}
    explicit = bool(params.get("allow_persistent_api_key_login") or params.get("codex_login_with_api_key"))
    if not explicit:
        warnings.append(
            "request key/env credential was supplied but not persisted into Codex auth; "
            "use existing Codex auth or explicitly enable codex_login_with_api_key"
        )
        return True, warnings
    login = getattr(client, "login_api_key", None)
    if not callable(login):
        warnings.append("Codex SDK does not expose login_api_key in this runtime")
        return True, warnings
    login(key)
    warnings.append("Codex API key login was requested explicitly; key value was not stored by Video Maker Editor")
    return True, warnings


def _open_client(module: Any, profile: dict[str, Any]):
    client_type = getattr(module, "Codex", None)
    if client_type is None:
        raise CodexProviderError("openai_codex.Codex is unavailable")
    return client_type(**_client_kwargs(module, profile))


def _client_call(profile: dict[str, Any], api_key: str | None, fn) -> tuple[Any, list[str]]:
    module = _sdk_module_or_error()
    warnings: list[str] = []
    client = _open_client(module, profile)
    close = getattr(client, "close", None)
    try:
        enter = getattr(client, "__enter__", None)
        exit_ = getattr(client, "__exit__", None)
        if callable(enter) and callable(exit_):
            with client as active:
                _supplied, auth_warnings = _maybe_login(active, profile, api_key)
                warnings.extend(auth_warnings)
                return fn(module, active), warnings
        _supplied, auth_warnings = _maybe_login(client, profile, api_key)
        warnings.extend(auth_warnings)
        return fn(module, client), warnings
    finally:
        if callable(close):
            try:
                close()
            except Exception:
                pass


def _execute_isolated_request(request: dict[str, Any]) -> dict[str, Any]:
    """Execute one SDK operation without adding another timeout thread."""
    kind = _safe_text(request.get("kind"), "", 40)
    profile = bridge_llm_settings.normalize_profile(
        dict(request.get("profile") or {}, provider=PROVIDER_ID)
    )
    api_key = _safe_text(request.get("api_key"), "", 32_768)

    if kind == "models":
        def call(_module, client):
            models_fn = getattr(client, "models", None)
            if not callable(models_fn):
                raise CodexProviderError("Codex SDK client does not expose models()")
            return _normalize_models(models_fn())

        models, warnings = _client_call(profile, api_key, call)
        return {"ok": True, "models": models, "warnings": warnings}

    if kind == "runtime":
        def call(_module, client):
            result: dict[str, Any] = {"account": {}, "models": []}
            account_fn = getattr(client, "account", None)
            if callable(account_fn):
                try:
                    result["account"] = _as_dict(account_fn())
                except Exception as exc:
                    result["account_error"] = _safe_text(exc, "", 500)
            models_fn = getattr(client, "models", None)
            if callable(models_fn):
                result["models"] = _normalize_models(models_fn())
            return result

        raw, warnings = _client_call(profile, api_key, call)
        return {
            "ok": True,
            "account": bounded_payload(raw.get("account") or {}, max_bytes=128 * 1024),
            "account_error": _safe_text(raw.get("account_error"), "", 500),
            "models": raw.get("models") if isinstance(raw.get("models"), list) else [],
            "warnings": warnings,
        }

    if kind == "logout":
        def call(_module, client):
            logout = getattr(client, "logout", None)
            if not callable(logout):
                raise CodexProviderError("Codex SDK client does not expose logout()")
            logout()
            return True

        _result, warnings = _client_call(profile, "", call)
        return {"ok": True, "logged_out": True, "warnings": warnings}

    if kind == "turn":
        input_text = _safe_text(request.get("input_text"), "", MAX_CODEX_INPUT_CHARS)
        turn_options = request.get("options") if isinstance(request.get("options"), dict) else {}
        output_schema = request.get("output_schema") if isinstance(request.get("output_schema"), dict) else None
        thread_mode = _safe_text(profile.get("thread_mode"), "new_per_request", 80)
        scope_key = _thread_scope_key(profile, turn_options)

        def call(module, client):
            thread_start = getattr(client, "thread_start", None)
            if not callable(thread_start):
                raise CodexProviderError("Codex SDK client does not expose thread_start()")
            explicit_thread_id = _safe_text(
                turn_options.get("thread_id") or turn_options.get("codex_thread_id"), "", 200
            )
            resume_thread_id = explicit_thread_id
            if not resume_thread_id and thread_mode == "resume_project":
                resume_thread_id = _stored_thread_id(scope_key)
            resumed = False
            if resume_thread_id:
                thread_resume = getattr(client, "thread_resume", None)
                if not callable(thread_resume):
                    raise CodexProviderError("Codex SDK client does not expose thread_resume()")
                thread = thread_resume(
                    resume_thread_id,
                    **_thread_kwargs(module, profile, turn_options),
                )
                resumed = True
            else:
                thread = thread_start(**_thread_kwargs(module, profile, turn_options))
            run = getattr(thread, "run", None)
            if not callable(run):
                raise CodexProviderError("Codex SDK thread does not expose run()")
            sdk_result = run(
                input_text,
                **_run_kwargs(module, profile, turn_options, output_schema=output_schema),
            )
            thread_id = _safe_text(getattr(thread, "id", ""), "", 200)
            if thread_mode == "resume_project" and thread_id:
                _remember_thread(scope_key, thread_id)
            normalized_result = {
                "id": _safe_text(_get(sdk_result, "id", ""), "", 160),
                "status": _safe_text(_get(sdk_result, "status", ""), "", 80),
                "error": _safe_text(_get(sdk_result, "error", ""), "", 1000),
                "text": _result_text(sdk_result),
                "usage": _usage(sdk_result),
            }
            return {
                "result": bounded_payload(normalized_result, max_bytes=2 * 1024 * 1024),
                "thread_id": thread_id,
                "thread_resumed": resumed,
            }

        turn, warnings = _client_call(profile, api_key, call)
        return {"ok": True, "turn": turn, "warnings": warnings}

    raise CodexProviderError(f"unknown isolated Codex operation: {kind or '<empty>'}")


def _isolated_sdk_call(
    request: dict[str, Any],
    timeout_seconds: int,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Run an SDK operation in a child that can be terminated conclusively."""
    module = sys.modules.get(SDK_MODULE)
    if module is not None and not getattr(module, "__file__", None):
        # Existing smoke suites inject an in-memory fake SDK. It cannot be
        # imported by a spawned interpreter, and its calls are deterministic.
        return _execute_isolated_request(request)
    worker = Path(__file__).with_name("bridge_codex_worker.py")
    encoded = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    worker_env = _portable_codex_env()
    result = run_process(
        [sys.executable, "-B", str(worker)],
        timeout=max(1, int(timeout_seconds)),
        cancel=cancel_event,
        input_bytes=encoded,
        max_input_bytes=2 * 1024 * 1024,
        max_output_bytes=4 * 1024 * 1024,
        terminate_grace=0.75,
        owner="codex-sdk-call",
        cwd=Path(__file__).resolve().parent,
        env=worker_env,
    )
    if result.canceled:
        raise CodexProviderError("Codex SDK call was cancelled and its worker terminated")
    if result.timed_out:
        raise TimeoutError(f"Codex SDK call exceeded {timeout_seconds} seconds; worker terminated")
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError) as exc:
        raise CodexProviderError(
            f"Codex SDK worker returned invalid JSON (rc={result.returncode})"
        ) from exc
    if not isinstance(payload, dict):
        raise CodexProviderError("Codex SDK worker returned a non-object result")
    if not payload.get("ok"):
        raise CodexProviderError(_safe_text(payload.get("worker_error"), "Codex SDK worker failed", 1000))
    return payload


def list_models(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=PROVIDER_ID))
    dep = _dependency_status()
    key = _credential_value(normalized, api_key)
    if not dep.get("installed"):
        return {
            "ok": False,
            "provider": PROVIDER_ID,
            "models": [],
            "total": 0,
            "state": "missing_dependency",
            "error": dep.get("error") or "openai-codex is not installed",
            "dependency": dep,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "credential_supplied": bool(key),
            "credential_ref": normalized.get("credential_ref", ""),
        }

    try:
        isolated = _isolated_sdk_call(
            {"kind": "models", "profile": normalized, "api_key": api_key or ""},
            _safe_int(normalized.get("timeout_seconds"), 120, 5, 900),
        )
        models = isolated.get("models") if isinstance(isolated.get("models"), list) else []
        warnings = isolated.get("warnings") if isinstance(isolated.get("warnings"), list) else []
    except Exception as exc:
        safe_error = _redact_text(exc, [key])
        log.warning("Codex SDK model list failed: %s", safe_error)
        return {
            "ok": False,
            "provider": PROVIDER_ID,
            "models": [],
            "total": 0,
            "state": "auth_required" if "auth" in safe_error.lower() or "login" in safe_error.lower() else "error",
            "error": safe_error,
            "dependency": dep,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "credential_supplied": bool(key),
            "credential_ref": normalized.get("credential_ref", ""),
        }
    return {
        "ok": True,
        "provider": PROVIDER_ID,
        "models": models,
        "total": len(models),
        "warnings": warnings,
        "dependency": dep,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "credential_supplied": bool(key),
        "credential_ref": normalized.get("credential_ref", ""),
    }


def runtime_status(profile: dict[str, Any], *, api_key: str | None = None,
                   previous_fingerprint: str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=PROVIDER_ID))
    dep = _dependency_status()
    key = _credential_value(normalized, api_key)
    models_result: dict[str, Any] = {"models": [], "warnings": []}
    account: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    warnings: list[str] = []
    state = "missing_dependency"
    ok = False

    if not dep.get("installed"):
        errors.append({"probe": "dependency", "state": "missing_dependency", "error": dep.get("error")})
    else:
        try:
            raw = _isolated_sdk_call(
                {"kind": "runtime", "profile": normalized, "api_key": api_key or ""},
                min(_safe_int(normalized.get("timeout_seconds"), 120, 5, 900), 30),
            )
            warnings.extend(raw.get("warnings") if isinstance(raw.get("warnings"), list) else [])
            account = raw.get("account") if isinstance(raw.get("account"), dict) else {}
            if raw.get("account_error"):
                warnings.append("account probe failed: " + _safe_text(raw.get("account_error"), "", 300))
            models_result = {"models": raw.get("models") if isinstance(raw.get("models"), list) else []}
            ok = True
            state = "ready"
        except Exception as exc:
            safe_error = _redact_text(exc, [key])
            state = "auth_required" if "auth" in safe_error.lower() or "login" in safe_error.lower() else "error"
            errors.append({"probe": "codex_sdk", "state": state, "error": safe_error})
            warnings.append(safe_error)

    models = models_result.get("models") if isinstance(models_result.get("models"), list) else []
    model_ids = [str(item.get("id") or "") for item in models if item.get("id")]
    selected = str(normalized.get("model") or "")
    selected_available = bool(selected and selected in set(model_ids))
    fingerprint = _fingerprint({
        "dependency": dep.get("version") or dep.get("state"),
        "state": state,
        "models": model_ids,
        "selected": selected,
        "sandbox": normalized.get("sandbox"),
        "thread_mode": normalized.get("thread_mode"),
    })
    previous = _RUNTIME_CACHE.get("codex")
    _RUNTIME_CACHE["codex"] = {"fingerprint": fingerprint, "updated_at": time.time()}
    cache = {
        "fingerprint": fingerprint,
        "previous_fingerprint": previous.get("fingerprint") if previous else "",
        "changed_since_last_probe": bool(previous and previous.get("fingerprint") != fingerprint),
        "changed_since_previous_fingerprint": bool(previous_fingerprint and previous_fingerprint != fingerprint),
    }
    cache["invalidated"] = bool(cache["changed_since_last_probe"] or cache["changed_since_previous_fingerprint"])
    if selected and models and not selected_available:
        warnings.append(f"selected Codex model is not in the visible model list: {selected}")
    safe_account = {}
    for key_name, value in account.items():
        if key_name.lower() in {"token", "access_token", "refresh_token", "api_key"}:
            safe_account[key_name] = _redact_secret(value)
        elif key_name.lower() in {"email", "user", "account_id", "id", "organization"}:
            safe_account[key_name] = _redact_secret(value) if key_name.lower() in {"id", "account_id"} else _safe_text(value, "", 160)
        else:
            safe_account[key_name] = value if isinstance(value, (str, int, float, bool, type(None))) else _safe_text(value, "", 200)
    return {
        "ok": ok,
        "state": state,
        "provider": PROVIDER_ID,
        "endpoint": {
            "base_url": "codex-sdk://local",
            "models_path": "Codex.models()",
            "chat_path": "Codex.thread_start().run()",
            "props_paths": [],
            "optional_paths": [],
        },
        "model": {
            "selected": selected,
            "selected_available": selected_available,
            "live_alias": selected,
            "ids": model_ids,
            "count": len(model_ids),
        },
        "capabilities": {
            "modalities": {"text": True, "vision": False, "audio": False},
            "context_length": None,
            "total_slots": normalized.get("max_concurrency"),
            "slots": {"count": normalized.get("max_concurrency"), "items": []},
            "structured_output": "sdk_output_schema",
            "model_supported_parameters": ["output_schema", "sandbox", "cwd", "effort", "service_tier"],
            "sandbox_modes": list(bridge_llm_settings.CODEX_SANDBOXES),
            "thread_modes": list(bridge_llm_settings.CODEX_THREAD_MODES),
        },
        "models": models[:200],
        "dependency": dep,
        "account": safe_account,
        "probes": {"codex_sdk": {"dependency": dep.get("state"), "account_seen": bool(safe_account), "model_count": len(models)}},
        "errors": errors,
        "warnings": warnings,
        "cache": cache,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "credential_supplied": bool(key),
        "credential_ref": normalized.get("credential_ref", ""),
    }


def _run_codex_turn(profile: dict[str, Any], messages: list[dict[str, Any]] | None = None, *,
                    prompt: str | None = None, options: dict[str, Any] | None = None,
                    api_key: str | None = None,
                    output_schema: dict[str, Any] | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=PROVIDER_ID))
    dep = _dependency_status()
    key = _credential_value(normalized, api_key)
    if not dep.get("installed"):
        return {
            "ok": False,
            "status": 503,
            "provider": PROVIDER_ID,
            "error": dep.get("error") or "openai-codex is not installed",
            "state": "missing_dependency",
            "dependency": dep,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    input_text = _messages_to_input(messages, prompt=prompt)
    if not input_text:
        return {"ok": False, "status": 400, "provider": PROVIDER_ID, "error": "at least one message or prompt is required"}

    option_source = dict(options) if isinstance(options, dict) else {}
    cancel_event = option_source.pop("_cancel_event", None)
    turn_options = copy.deepcopy(option_source)
    if cancel_event is not None and not hasattr(cancel_event, "is_set"):
        cancel_event = None
    scope_key = _thread_scope_key(normalized, turn_options)

    try:
        isolated = _isolated_sdk_call(
            {
                "kind": "turn",
                "profile": normalized,
                "api_key": api_key or "",
                "input_text": input_text,
                "options": turn_options,
                "output_schema": output_schema,
            },
            _safe_int(normalized.get("timeout_seconds"), 120, 5, 900),
            cancel_event=cancel_event,
        )
        turn = isolated.get("turn") if isinstance(isolated.get("turn"), dict) else {}
        warnings = isolated.get("warnings") if isinstance(isolated.get("warnings"), list) else []
        result = turn.get("result") if isinstance(turn, dict) else turn
        thread_id = _safe_text(turn.get("thread_id"), "", 200) if isinstance(turn, dict) else ""
        thread_resumed = bool(turn.get("thread_resumed")) if isinstance(turn, dict) else False
    except Exception as exc:
        safe_error = _redact_text(exc, [key])
        return {
            "ok": False,
            "status": 502,
            "provider": PROVIDER_ID,
            "model": normalized.get("model", ""),
            "error": safe_error,
            "state": "auth_required" if "auth" in safe_error.lower() or "login" in safe_error.lower() else "error",
            "dependency": dep,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    status = str(_get(result, "status", "") or "").lower()
    error = _get(result, "error", None)
    if status in {"failed", "cancelled", "canceled", "error"} or error:
        return {
            "ok": False,
            "status": 502,
            "provider": PROVIDER_ID,
            "model": normalized.get("model", ""),
            "error": _safe_text(error or status or "Codex turn failed", "", 1000),
            "dependency": dep,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "usage": _usage(result),
        }
    text = _result_text(result)
    return {
        "ok": True,
        "provider": PROVIDER_ID,
        "model": normalized.get("model", ""),
        "message": {"role": "assistant", "content": text},
        "text": text,
        "finish_reason": status or "completed",
        "usage": _usage(result),
        "warnings": warnings,
        "dependency": dep,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "codex": {
            "turn_id": _safe_text(_get(result, "id", ""), "", 160),
            "thread_id": thread_id,
            "thread_resumed": thread_resumed,
            "thread_scope": scope_key,
            "status": status or "completed",
            "sandbox": normalized.get("sandbox"),
            "thread_mode": normalized.get("thread_mode"),
        },
    }


def chat_completion(profile: dict[str, Any], messages: list[dict[str, Any]] | None = None, *,
                    prompt: str | None = None, options: dict[str, Any] | None = None,
                    api_key: str | None = None) -> dict[str, Any]:
    return _run_codex_turn(profile, messages, prompt=prompt, options=options, api_key=api_key)


def _balanced_json_slice(text: str) -> str | None:
    source = str(text or "").strip()
    if source.startswith("```") and "\n" in source:
        source = source.split("\n", 1)[1].rsplit("\n", 1)[0].strip()
    decoder = json.JSONDecoder()
    for idx, char in enumerate(source):
        if char not in "[{":
            continue
        try:
            _value, end = decoder.raw_decode(source[idx:])
            return source[idx:idx + end]
        except json.JSONDecodeError:
            continue
    return None


def _parse_json(text: str) -> tuple[Any | None, str]:
    try:
        return json.loads(str(text or "")), ""
    except json.JSONDecodeError as first_exc:
        sliced = _balanced_json_slice(str(text or ""))
        if not sliced:
            return None, f"response was not valid JSON: {first_exc}"
        try:
            return json.loads(sliced), ""
        except json.JSONDecodeError as exc:
            return None, f"response JSON could not be parsed: {exc}"


def _schema_type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _validate_json_schema(value: Any, schema: Any, path: str = "$") -> list[str]:
    if not isinstance(schema, dict):
        return []
    errors: list[str] = []
    expected = schema.get("type")
    if isinstance(expected, list):
        if not any(_schema_type_matches(value, str(item)) for item in expected):
            errors.append(f"{path}: expected one of {', '.join(map(str, expected))}")
            return errors
    elif isinstance(expected, str) and not _schema_type_matches(value, expected):
        errors.append(f"{path}: expected {expected}")
        return errors
    if "enum" in schema and isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        errors.append(f"{path}: value is not in enum")
    if isinstance(value, dict):
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        for key in required:
            if key not in value:
                errors.append(f"{path}.{key}: required property missing")
        properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for key, item in value.items():
            if key in properties:
                errors.extend(_validate_json_schema(item, properties[key], f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{key}: additional property not allowed")
            if len(errors) >= 20:
                break
    elif isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value[:256]):
                errors.extend(_validate_json_schema(item, item_schema, f"{path}[{index}]"))
                if len(errors) >= 20:
                    break
    return errors[:20]


def _structured_messages(messages: list[dict[str, Any]] | None, prompt: str | None,
                         schema: dict[str, Any], previous_error: str = "") -> list[dict[str, str]]:
    base = _messages_to_input(messages, prompt=prompt)
    instruction = (
        "Return only JSON matching this JSON Schema. Do not include markdown or commentary.\n"
        f"JSON Schema: {json.dumps(schema, ensure_ascii=False, sort_keys=True)}"
    )
    if previous_error:
        instruction += f"\nPrevious validation error: {previous_error}"
    return [
        {"role": "system", "content": instruction},
        {"role": "user", "content": base},
    ]


def _codex_strict_schema_compatible(schema: Any) -> bool:
    """Whether a schema satisfies the SDK/API strict response-format subset."""
    if not isinstance(schema, dict):
        return True
    expected = schema.get("type")
    if expected == "object":
        if schema.get("additionalProperties") is not False:
            return False
        properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        if set(required) != set(properties):
            return False
        if any(not _codex_strict_schema_compatible(item) for item in properties.values()):
            return False
    if expected == "array" and isinstance(schema.get("items"), dict):
        return _codex_strict_schema_compatible(schema["items"])
    for keyword in ("anyOf", "oneOf", "allOf"):
        variants = schema.get(keyword)
        if isinstance(variants, list) and any(not _codex_strict_schema_compatible(item) for item in variants):
            return False
    return True


def structured_completion(profile: dict[str, Any], messages: list[dict[str, Any]] | None = None, *,
                          prompt: str | None = None, schema: dict[str, Any] | None = None,
                          options: dict[str, Any] | None = None, api_key: str | None = None) -> dict[str, Any]:
    if not isinstance(schema, dict):
        return {"ok": False, "status": 400, "provider": PROVIDER_ID, "error": "schema must be a JSON object"}
    attempts: list[dict[str, Any]] = []
    last_error = ""
    strict_schema = _codex_strict_schema_compatible(schema)
    option_source = dict(options) if isinstance(options, dict) else {}
    cancel_event = option_source.pop("_cancel_event", None)
    attempt_options = copy.deepcopy(option_source)
    if cancel_event is not None:
        attempt_options["_cancel_event"] = cancel_event
    for attempt in range(MAX_STRUCTURED_RETRIES):
        result = _run_codex_turn(
            profile,
            _structured_messages(messages, prompt, schema, last_error),
            options=attempt_options,
            api_key=api_key,
            output_schema=schema if strict_schema else None,
        )
        thread_id = _safe_text((result.get("codex") or {}).get("thread_id"), "", 200)
        if thread_id:
            # A schema-repair attempt is part of the same logical request even
            # when the configured mode creates a new thread per request.
            attempt_options["thread_id"] = thread_id
        attempts.append({
            "ok": bool(result.get("ok")),
            "error": result.get("error", ""),
            "finish_reason": result.get("finish_reason"),
        })
        if not result.get("ok"):
            result["attempts"] = attempts
            return result
        parsed, parse_error = _parse_json(str(result.get("text") or ""))
        if parse_error:
            attempts[-1]["parse_error"] = parse_error
            last_error = parse_error
            continue
        schema_errors = _validate_json_schema(parsed, schema)
        if schema_errors:
            attempts[-1]["schema_errors"] = schema_errors[:5]
            last_error = "; ".join(schema_errors[:5])
            continue
        warnings = list(result.get("warnings") or [])
        if not strict_schema:
            warnings.append("Codex strict output_schema was omitted for a flexible schema; prompt validation remained enabled")
        return {
            "ok": True,
            "provider": PROVIDER_ID,
            "model": result.get("model", ""),
            "json": parsed,
            "text": result.get("text") or "",
            "usage": result.get("usage") or {},
            "elapsed_ms": result.get("elapsed_ms") or 0,
            "attempts": attempts,
            "warnings": warnings,
            "codex": result.get("codex") or {},
        }
    return {
        "ok": False,
        "status": 422,
        "provider": PROVIDER_ID,
        "model": bridge_llm_settings.normalize_profile(profile).get("model", ""),
        "error": last_error or "Codex did not return valid structured JSON",
        "attempts": attempts,
    }


def compatibility_probe(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    normalized = bridge_llm_settings.normalize_profile(dict(profile or {}, provider=PROVIDER_ID))
    status = runtime_status(normalized, api_key=api_key)
    ready = bool(status.get("ok"))
    return {
        "ok": ready,
        "state": status.get("state") or "unknown",
        "provider": PROVIDER_ID,
        "model": normalized.get("model", ""),
        "warnings": status.get("warnings") or [],
        "support": {
            "json_schema": ready,
            "json_object": ready,
            "prompt_json": ready,
            "tool_calls": False,
            "streaming": "sdk_available" if ready else "not_tested",
            "usage": ready,
            "timings": False,
        },
        "probes": {
            "runtime_status": {
                "ok": ready,
                "state": status.get("state"),
                "dependency": status.get("dependency"),
            },
        },
        "execution_policy": {
            "tools_executed": False,
            "mutations_allowed": normalized.get("sandbox") != "read_only",
            "sandbox": normalized.get("sandbox"),
        },
        "elapsed_ms": status.get("elapsed_ms", 0),
    }


def test_provider(profile: dict[str, Any], *, api_key: str | None = None) -> dict[str, Any]:
    result = list_models(profile, api_key=api_key)
    if result.get("ok"):
        result["message"] = f"Codex SDK listed {int(result.get('total') or 0)} model(s)"
    return result


def _load_codex_install_catalog() -> tuple[dict[str, Any], Path]:
    for path in (_MANUAL_CODEX_CATALOG, _SHIPPED_CODEX_CATALOG):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError) as exc:
            return {"schema": "invalid", "versions": {}, "error": str(exc)[:500]}, path
        if isinstance(raw, dict):
            return raw, path
    return {"schema": "missing", "versions": {}}, _SHIPPED_CODEX_CATALOG


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _codex_bundle_spec(version: str) -> dict[str, Any]:
    catalog, catalog_path = _load_codex_install_catalog()
    if catalog.get("schema") != "vme.codex-sdk-wheel-catalog.v1":
        raise RuntimeError(f"Codex SDK wheel catalog is unavailable or malformed: {catalog_path}")
    if (
        str(catalog.get("package") or "") != SDK_PACKAGE
        or str(catalog.get("module") or "") != SDK_MODULE
        or catalog.get("automatic_network_install") is not False
    ):
        raise RuntimeError("Codex SDK wheel catalog identity/policy is invalid")
    entry = (catalog.get("versions") or {}).get(str(version))
    if not isinstance(entry, dict):
        raise RuntimeError(
            f"Codex SDK {version!r} is not present in the approved hashed wheel catalog; "
            f"manual/offline catalogs belong at {_MANUAL_CODEX_CATALOG}"
        )
    lock_rel = str(entry.get("lock_file") or "requirements.lock")
    wheelhouse_rel = str(entry.get("wheelhouse") or "wheels")
    base = catalog_path.parent.resolve()
    lock_path = (base / lock_rel).resolve()
    wheelhouse = (base / wheelhouse_rel).resolve()
    try:
        lock_path.relative_to(base)
        wheelhouse.relative_to(base)
    except ValueError as exc:
        raise RuntimeError("Codex SDK catalog paths escape the catalog directory") from exc
    if not lock_path.is_file() or not wheelhouse.is_dir():
        raise RuntimeError("Codex SDK offline lock/wheelhouse is incomplete")
    lock_sha = hashlib.sha256(lock_path.read_bytes()).hexdigest()
    if lock_sha != str(entry.get("lock_sha256") or "").lower():
        raise RuntimeError("Codex SDK requirements lock hash mismatch")
    files = [bridge_acquisition.FileSpec.from_mapping(row) for row in (entry.get("files") or [])]
    if not files:
        raise RuntimeError("Codex SDK approved version has no wheel file manifest")
    packages = [str(item).strip() for item in (entry.get("packages") or []) if str(item).strip()]
    if SDK_PACKAGE + "==" + str(version) not in packages:
        raise RuntimeError("Codex SDK catalog does not pin the requested package version")
    lock_packages: list[str] = []
    try:
        for raw in lock_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            package = line.split("--hash=", 1)[0].strip()
            if "==" not in package or "--hash=sha256:" not in line:
                raise RuntimeError("Codex SDK requirements lock contains an unpinned row")
            lock_packages.append(package)
    except UnicodeError as exc:
        raise RuntimeError("Codex SDK requirements lock is not UTF-8") from exc
    if packages != lock_packages or len(packages) != len(set(packages)):
        raise RuntimeError("Codex SDK catalog packages do not exactly match its requirements lock")
    if len({item.path for item in files}) != len(files):
        raise RuntimeError("Codex SDK catalog contains duplicate wheel filenames")
    if len(files) != len(packages):
        raise RuntimeError("Codex SDK wheel manifest does not match its locked package count")
    max_install = int(entry.get("max_install_bytes") or 0)
    if max_install < sum(item.bytes for item in files):
        raise RuntimeError("Codex SDK install cap is smaller than its wheel set")
    return {
        "catalog_path": catalog_path,
        "catalog": catalog,
        "entry": entry,
        "lock_path": lock_path,
        "lock_sha256": lock_sha,
        "wheelhouse": wheelhouse,
        "files": files,
        "packages": packages,
        "max_install_bytes": max_install,
        "license": str(entry.get("license") or "upstream wheel metadata"),
        "compatibility": [str(item) for item in (entry.get("compatibility") or [])],
    }


def portable_install_status() -> dict[str, Any]:
    dep = _dependency_status()
    pydeps_root = _codex_extension_root()
    catalog, catalog_path = _load_codex_install_catalog()
    catalog_valid = (
        catalog.get("schema") == "vme.codex-sdk-wheel-catalog.v1"
        and str(catalog.get("package") or "") == SDK_PACKAGE
        and str(catalog.get("module") or "") == SDK_MODULE
        and catalog.get("automatic_network_install") is False
        and isinstance(catalog.get("versions"), dict)
    )
    versions = (
        sorted(str(value) for value in catalog["versions"] if str(value).strip())
        if catalog_valid
        else []
    )
    try:
        inside_data = pydeps_root.resolve().is_relative_to(DATA_DIR.resolve())
    except (OSError, AttributeError):
        try:
            pydeps_root.resolve().relative_to(DATA_DIR.resolve())
            inside_data = True
        except (OSError, ValueError):
            inside_data = False
    return {
        "ok": True,
        "provider": PROVIDER_ID,
        "dependency": dep,
        "install_target": str(pydeps_root),
        "install_target_inside_data_dir": inside_data,
        "package": SDK_PACKAGE,
        "install_command": [],
        "install_on_demand": bool(versions),
        "automatic_network_install": False,
        "unconstrained_pip_resolution": False,
        "approved_versions": versions,
        "catalog_valid": catalog_valid,
        "catalog": str(catalog_path),
        "manual_catalog_destination": str(_MANUAL_CODEX_CATALOG),
        "manual_import": True,
        "install_policy": "hashed-offline-wheelhouse-only",
        "publish_mode": "versioned_atomic_pointer",
        "active_extension_path": _ACTIVE_EXTENSION_PATH,
        "rollback_available": bool(
            _read_json_object(pydeps_root / "active.json").get("previous_relative_path")
        ),
    }


def _install_job_snapshot(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    public = {
        key: copy.deepcopy(value)
        for key, value in job.items()
        if not key.startswith("_")
    }
    public["lifecycle"] = standardize_job_snapshot(public)
    return public


def get_install_job(job_id: str = "") -> dict[str, Any] | None:
    with _INSTALL_LOCK:
        _reap_install_jobs_locked()
        if job_id:
            return _install_job_snapshot(_INSTALL_JOBS.get(str(job_id)))
        return _install_job_snapshot(_INSTALL_JOBS.get(_LATEST_INSTALL_JOB_ID))


def _reap_install_jobs_locked() -> None:
    terminal = {"succeeded", "failed", "cancelled", "timed-out"}
    cutoff = time.time() - _INSTALL_HISTORY_TTL_SECONDS
    rows = [
        (job_id, job)
        for job_id, job in _INSTALL_JOBS.items()
        if job.get("state") in terminal
    ]
    remove = {
        job_id for job_id, job in rows
        if float(job.get("finished_at") or 0.0) < cutoff
    }
    remaining = [(job_id, job) for job_id, job in rows if job_id not in remove]
    remaining.sort(key=lambda row: float(row[1].get("finished_at") or 0.0))
    if len(remaining) > _INSTALL_HISTORY_LIMIT:
        remove.update(job_id for job_id, _job in remaining[:-_INSTALL_HISTORY_LIMIT])
    for job_id in remove:
        _INSTALL_JOBS.pop(job_id, None)
        _INSTALL_CANCEL_EVENTS.pop(job_id, None)
        future = _INSTALL_FUTURES.get(job_id)
        if future is None or future.done():
            _INSTALL_FUTURES.pop(job_id, None)


def _set_install_job(job_id: str, **updates: Any) -> None:
    with _INSTALL_LOCK:
        job = _INSTALL_JOBS.get(job_id)
        if not job:
            return
        for key, value in updates.items():
            job[key] = bounded_payload(
                value,
                max_bytes=64 * 1024 if key == "log_tail" else 32 * 1024,
            )
        job["updated_at"] = time.time()
        if updates.get("state") in {"succeeded", "failed", "cancelled", "timed-out"}:
            job["terminal"] = True
            job["finished_at"] = time.time()
            flight_key = str(job.get("_flight_key") or "")
            if _INSTALL_SINGLEFLIGHT.get(flight_key) == job_id:
                _INSTALL_SINGLEFLIGHT.pop(flight_key, None)
            _INSTALL_CANCEL_EVENTS.pop(job_id, None)
            _reap_install_jobs_locked()


def _publish_codex_version(target: Path, version_dir: Path, package_spec: str) -> None:
    global _ACTIVE_EXTENSION_PATH
    del package_spec
    bridge_acquisition.activate_existing_version(target, version_dir)
    _ACTIVE_EXTENSION_PATH = _set_active_extension_path(version_dir)


def _codex_import_probe(
    python_exe: str,
    candidate: Path,
    *,
    timeout: float,
    cancel_event: threading.Event | None = None,
):
    verify_env = _portable_codex_env()
    verify_env["PYTHONPATH"] = str(candidate)
    return run_process(
        [
            python_exe,
            "-B",
            "-c",
            (
                "import importlib, json; "
                f"m=importlib.import_module({SDK_MODULE!r}); "
                "print(json.dumps({'ok': True, 'module': m.__name__}))"
            ),
        ],
        timeout=max(0.1, float(timeout)),
        cancel=cancel_event,
        max_output_bytes=64 * 1024,
        owner="codex-install-verify",
        env=verify_env,
    )


def _run_install_job(
    job_id: str,
    python_exe: str,
    target: Path,
    package_spec: str,
    timeout_seconds: int,
) -> None:
    cancel_event = _INSTALL_CANCEL_EVENTS.get(job_id) or threading.Event()
    staging = target / ".staging" / job_id
    started = time.monotonic()
    output_parts: list[str] = []

    def remaining(cap: float | None = None) -> float:
        value = max(0.1, timeout_seconds - (time.monotonic() - started))
        return min(value, cap) if cap is not None else value

    try:
        _set_install_job(job_id, state="running")
        if "==" not in package_spec:
            raise RuntimeError("Codex SDK installation requires an exact approved version")
        requested_version = package_spec.split("==", 1)[1]
        bundle = _codex_bundle_spec(requested_version)
        with bridge_acquisition.asset_lock(
            "codex-sdk",
            requested_version,
            timeout_seconds=remaining(),
            cancel_event=cancel_event,
        ):
            final_dir = target / "versions" / requested_version
            existing = bridge_acquisition.validate_tree(final_dir) if final_dir.is_dir() else {}
            existing_manifest = existing.get("manifest") or {}
            if (
                existing.get("ok")
                and str(existing_manifest.get("asset_id") or "") == "codex-sdk"
                and str(existing_manifest.get("version") or "") == requested_version
            ):
                verify = _codex_import_probe(
                    python_exe,
                    final_dir,
                    timeout=remaining(60.0),
                    cancel_event=cancel_event,
                )
                output_parts.extend([verify.stdout, verify.stderr])
                if verify.canceled:
                    _set_install_job(job_id, state="cancelled", error="install cancelled")
                    return
                if verify.timed_out:
                    _set_install_job(job_id, state="timed-out", error="retained package verification timed out")
                    return
                if verify.returncode != 0:
                    raise RuntimeError("retained Codex SDK version failed isolated import verification")
                _publish_codex_version(target, final_dir, package_spec)
                _set_install_job(
                    job_id,
                    state="succeeded",
                    returncode=0,
                    reused_verified_version=True,
                    dependency=dependency_status(),
                )
                return
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True, exist_ok=False)
            wheelhouse = staging / ".wheelhouse"
            wheelhouse.mkdir(parents=True, exist_ok=False)
            lock_copy = staging / "requirements.lock"
            files: list[bridge_acquisition.FileSpec] = bundle["files"]
            wheel_bytes = sum(item.bytes for item in files)
            with bridge_acquisition.reserve_disk(
                target,
                int(bundle["max_install_bytes"]) + wheel_bytes + 32 * 1024 * 1024,
                owner=f"codex-sdk@{requested_version}",
            ):
                for index, file_spec in enumerate(files):
                    source = Path(bundle["wheelhouse"]) / file_spec.path
                    bridge_acquisition.acquire_file(
                        file_spec,
                        wheelhouse / file_spec.path,
                        cancel_event=cancel_event,
                        timeout_seconds=remaining(300.0),
                        max_bytes=file_spec.bytes,
                        source_override=source,
                        owner=f"codex-sdk-wheel:{index}",
                        reserve=False,
                    )
                lock_copy.write_bytes(Path(bundle["lock_path"]).read_bytes())
                records = _install_hashed_wheels(
                    wheelhouse,
                    files,
                    list(bundle["packages"]),
                    staging,
                    max_install_bytes=int(bundle["max_install_bytes"]),
                    cancel_event=cancel_event,
                )
                output_parts.append(
                    "Installed approved offline wheel set without pip: "
                    + ", ".join(
                        f"{item['distribution']}=={item['version']}" for item in records
                    )
                )
                shutil.rmtree(wheelhouse, ignore_errors=True)
                lock_copy.unlink(missing_ok=True)
                installed_bytes = sum(
                    path.stat().st_size
                    for path in staging.rglob("*")
                    if path.is_file()
                )
                if installed_bytes > int(bundle["max_install_bytes"]):
                    raise RuntimeError(
                        f"Codex SDK expanded to {installed_bytes} bytes; "
                        f"cap is {int(bundle['max_install_bytes'])}"
                    )

            verify = _codex_import_probe(
                python_exe,
                staging,
                timeout=remaining(60.0),
                cancel_event=cancel_event,
            )
            output_parts.extend([verify.stdout, verify.stderr])
            if verify.canceled:
                _set_install_job(job_id, state="cancelled", error="install cancelled")
                return
            if verify.timed_out:
                _set_install_job(job_id, state="timed-out", error="installed package verification timed out")
                return
            if verify.returncode != 0:
                _set_install_job(
                    job_id,
                    state="failed",
                    returncode=verify.returncode,
                    error="installed Codex SDK failed isolated import verification",
                    log_tail=_tail("\n".join(output_parts)),
                )
                return

            manifest = bridge_acquisition.build_tree_manifest(
                staging,
                asset_id="codex-sdk",
                version=requested_version,
                source=f"offline wheel catalog: {bundle['catalog_path']}",
                license_name=str(bundle["license"]),
                compatibility=list(bundle["compatibility"]),
                cancel_event=cancel_event,
            )
            published = bridge_acquisition.publish_version(
                target,
                staging,
                manifest,
                retain_versions=2,
            )
            final_dir = Path(str(published["version_path"]))
            _set_active_extension_path(final_dir)
            _set_install_job(
                job_id,
                state="succeeded",
                returncode=0,
                log_tail=_tail("\n".join(output_parts)),
                published_path=str(final_dir),
                dependency=dependency_status(),
            )
    except (InterruptedError, bridge_acquisition.AcquisitionCancelled) as exc:
        _set_install_job(job_id, state="cancelled", error=_safe_text(exc, "install cancelled", 1000))
    except TimeoutError as exc:
        _set_install_job(job_id, state="timed-out", error=_safe_text(exc, "install timed out", 1000))
    except Exception as exc:
        _set_install_job(job_id, state="failed", error=_safe_text(exc, "install failed", 1000))
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def install_dependency_async(
    *,
    confirm: bool = False,
    timeout_seconds: int = 900,
    version: str = "",
) -> dict[str, Any]:
    global _LATEST_INSTALL_JOB_ID
    status = portable_install_status()
    safe_version = _safe_text(version, "", 80)
    if safe_version and any(
        char not in "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ._-+"
        for char in safe_version
    ):
        return {"ok": False, "status": 400, "error": "invalid Codex SDK version"}
    if not confirm:
        return {
            "ok": False,
            "status": 400,
            "error": "confirm=true is required before installing optional Codex SDK dependency",
            "install_status": status,
        }
    installed = status.get("dependency", {})
    if installed.get("installed") and (
        not safe_version or str(installed.get("version") or "") == safe_version
    ):
        return {
            "ok": True,
            "already_installed": True,
            "job": {
                "id": "",
                "state": "succeeded",
                "package": SDK_PACKAGE,
                "dependency": status.get("dependency"),
                "terminal": True,
            },
        }
    if not safe_version:
        return {
            "ok": False,
            "status": 400,
            "error": (
                "an exact approved Codex SDK version is required; "
                "the shipped catalog currently has no installable Python SDK release"
            ),
            "install_status": status,
        }
    approved_versions = {
        str(item) for item in (status.get("approved_versions") or []) if str(item).strip()
    }
    if safe_version not in approved_versions:
        return {
            "ok": False,
            "status": 400,
            "error": f"Codex SDK {safe_version!r} is not in the approved offline catalog",
            "install_status": status,
        }
    if not status.get("install_target_inside_data_dir"):
        return {
            "ok": False,
            "status": 400,
            "error": "refusing to install Codex SDK outside the persistent app extension directory",
            "install_status": status,
        }
    package_spec = SDK_PACKAGE + (f"=={safe_version}" if safe_version else "")
    target = Path(status["install_target"]).resolve()
    python_exe = str(Path(os.environ.get("VME_PYTHON") or sys.executable).resolve())
    flight_key = hashlib.sha256(f"{target}|{package_spec}".encode("utf-8")).hexdigest()
    with _INSTALL_LOCK:
        _reap_install_jobs_locked()
        existing_id = _INSTALL_SINGLEFLIGHT.get(flight_key, "")
        existing = _INSTALL_JOBS.get(existing_id)
        if existing and existing.get("state") not in {"succeeded", "failed", "cancelled", "timed-out"}:
            _LATEST_INSTALL_JOB_ID = existing_id
            return {"ok": True, "deduplicated": True, "job": _install_job_snapshot(existing)}
        job_id = "codex_install_" + uuid.uuid4().hex[:16]
        now = time.time()
        job = {
            "id": job_id,
            "state": "queued",
            "package": package_spec,
            "install_target": str(target),
            "publish_mode": "versioned_atomic_pointer",
            "command": [
                "<internal-wheel-installer>", "--offline", "--require-hashes",
                "--target", "<staging>", "--lock", "<approved-lock>",
            ],
            "network_resolution": False,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
            "returncode": None,
            "error": "",
            "log_tail": "",
            "terminal": False,
            "_flight_key": flight_key,
        }
        cancel_event = threading.Event()
        _INSTALL_JOBS[job_id] = job
        _INSTALL_CANCEL_EVENTS[job_id] = cancel_event
        _INSTALL_SINGLEFLIGHT[flight_key] = job_id
        _LATEST_INSTALL_JOB_ID = job_id
    try:
        future = _INSTALL_EXECUTOR.submit(
            _run_install_job,
            job_id,
            python_exe,
            target,
            package_spec,
            _safe_int(timeout_seconds, 900, 60, 3600),
            owner=f"codex-install:{flight_key[:12]}",
        )
    except AdmissionRejected as exc:
        _set_install_job(job_id, state="failed", error=str(exc))
        return {
            "ok": False,
            "status": exc.status,
            "error": str(exc),
            "retry_after": exc.retry_after,
            "job": get_install_job(job_id),
        }
    with _INSTALL_LOCK:
        _INSTALL_FUTURES[job_id] = future

    def release(_future: Any) -> None:
        with _INSTALL_LOCK:
            _INSTALL_FUTURES.pop(job_id, None)

    future.add_done_callback(release)
    return {"ok": True, "job": _install_job_snapshot(job)}


def install_job_metrics() -> dict[str, Any]:
    with _INSTALL_LOCK:
        _reap_install_jobs_locked()
        active = sum(
            1 for job in _INSTALL_JOBS.values()
            if job.get("state") not in {"succeeded", "failed", "cancelled", "timed-out"}
        )
        return {
            "retained": len(_INSTALL_JOBS),
            "active": active,
            "singleflight_keys": len(_INSTALL_SINGLEFLIGHT),
            "cancel_events": len(_INSTALL_CANCEL_EVENTS),
            "futures": len(_INSTALL_FUTURES),
            "history_limit": _INSTALL_HISTORY_LIMIT,
            "history_ttl_seconds": _INSTALL_HISTORY_TTL_SECONDS,
            "executor": _INSTALL_EXECUTOR.metrics(),
        }


def cancel_install_job(job_id: str) -> dict[str, Any] | None:
    with _INSTALL_LOCK:
        job = _INSTALL_JOBS.get(str(job_id or ""))
        if not job:
            return None
        if job.get("state") in {"succeeded", "failed", "cancelled", "timed-out"}:
            return _install_job_snapshot(job)
        now = time.time()
        event = _INSTALL_CANCEL_EVENTS.get(str(job_id))
        if event:
            event.set()
        future = _INSTALL_FUTURES.get(str(job_id))
        if job.get("state") == "queued" and future is not None and future.cancel():
            job.update(
                state="cancelled",
                error="Codex SDK install cancelled before start",
                updated_at=now,
                finished_at=now,
                terminal=True,
            )
            _INSTALL_CANCEL_EVENTS.pop(str(job_id), None)
            flight_key = str(job.get("_flight_key") or "")
            if _INSTALL_SINGLEFLIGHT.get(flight_key) == str(job_id):
                _INSTALL_SINGLEFLIGHT.pop(flight_key, None)
        else:
            job.update(
                state="cancel-requested",
                cancel_requested_at=job.get("cancel_requested_at") or now,
                updated_at=now,
            )
        return _install_job_snapshot(job)


def rollback_dependency() -> dict[str, Any]:
    global _ACTIVE_EXTENSION_PATH
    root = _codex_extension_root().resolve()
    pointer = _read_json_object(root / "active.json")
    previous = str(pointer.get("previous_relative_path") or "")
    if not previous:
        raise RuntimeError("no previous Codex SDK version is available")
    candidate = (root / Path(previous)).resolve()
    try:
        candidate.relative_to((root / "versions").resolve())
    except ValueError as exc:
        raise RuntimeError("previous Codex SDK pointer escapes the version root") from exc
    if candidate.parent != (root / "versions").resolve():
        raise RuntimeError("previous Codex SDK pointer is not a direct version child")
    checked = bridge_acquisition.validate_tree(candidate)
    manifest = checked.get("manifest") or {}
    if (
        not checked.get("ok")
        or str(manifest.get("asset_id") or "") != "codex-sdk"
        or str(manifest.get("version") or "") != candidate.name
    ):
        raise RuntimeError("previous Codex SDK version failed identity/integrity validation")
    verify = _codex_import_probe(sys.executable, candidate, timeout=60.0)
    if verify.timed_out or verify.returncode != 0:
        raise RuntimeError("previous Codex SDK version failed isolated import verification")
    result = bridge_acquisition.rollback_active(root)
    active_path = Path(str(result.get("version_path") or ""))
    _ACTIVE_EXTENSION_PATH = _set_active_extension_path(active_path)
    return {
        "ok": True,
        "rollback": result,
        "dependency": dependency_status(),
        "restart_required": True,
        "message": "Rollback is active for new processes; restart the app before using Codex SDK.",
    }


def shutdown_install_jobs(timeout: float = 5.0) -> dict[str, Any]:
    _INSTALL_EXECUTOR.close_admission()
    with _INSTALL_LOCK:
        rows = list(_INSTALL_FUTURES.items())
        for event in _INSTALL_CANCEL_EVENTS.values():
            event.set()
    queued = 0
    for job_id, future in rows:
        if future.cancel():
            queued += 1
            _set_install_job(job_id, state="cancelled", error="application shutdown")
    _INSTALL_EXECUTOR.shutdown(wait=False, cancel_futures=True)
    deadline = time.monotonic() + max(0.1, float(timeout))
    while time.monotonic() < deadline:
        with _INSTALL_LOCK:
            remaining = sum(1 for future in _INSTALL_FUTURES.values() if not future.done())
        if not remaining:
            break
        time.sleep(0.025)
    with _INSTALL_LOCK:
        remaining = sum(1 for future in _INSTALL_FUTURES.values() if not future.done())
    return {"queued_canceled": queued, "remaining": remaining}
