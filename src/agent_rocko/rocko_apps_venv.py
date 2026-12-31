"""3-tier shared-base + isolated-.venv overlay resolver for Rocko Apps v1."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Mapping
import venv

from .rocko_apps_contracts import (
    RockoAppError,
    RockoAppManifest,
    normalize_distribution_name,
)

DEFAULT_ROCKO_PYTHON_VERSION = "3.14.7"

_FORWARDED_NETWORK_ENV_KEYS: tuple[str, ...] = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "all_proxy",
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "PIP_CERT",
)
_FORWARDED_WINDOWS_ENV_KEYS: tuple[str, ...] = (
    "SYSTEMROOT",
    "COMSPEC",
)


def _forward_tool_env(
    base_env: dict[str, str],
    source_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Forward allowlisted proxy, corporate CA, and required Windows env vars into tool subprocesses."""
    src = os.environ if source_env is None else source_env
    out = dict(base_env)
    seen_nt_upper: set[str] = set()
    for key in _FORWARDED_NETWORK_ENV_KEYS:
        if os.name == "nt" and source_env is None:
            upper = key.upper()
            if upper in seen_nt_upper:
                continue
            val = src.get(upper)
            if val is not None and val.strip():
                out[upper] = val
                seen_nt_upper.add(upper)
        else:
            val = src.get(key)
            if val is not None and val.strip():
                out[key] = val
    if os.name == "nt":
        for key in _FORWARDED_WINDOWS_ENV_KEYS:
            val = src.get(key)
            if val is not None and val.strip():
                out[key] = val
    return out

# Inline bootstrap executed under `python -I -B` for Tier 1/2 invocations.
# Parses host-owned `.rocko/shared.pth` strictly as directory paths (never
# executing arbitrary `.pth` import statements), loads app entrypoint `invoke`,
# reads one JSON request line from stdin, and writes one JSON response line.
_APP_BOOTSTRAP_CODE = r"""
import importlib.util
import json
import os
from pathlib import Path
import sys

def _add_paths_from_file(path_file: str) -> None:
    if not path_file:
        return
    p = Path(path_file)
    if not p.is_file():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("import "):
            raise RuntimeError("executable .pth directives are forbidden")
        resolved = str(Path(line).resolve())
        if resolved not in sys.path:
            sys.path.append(resolved)

def main() -> int:
    app_dir = Path(os.environ["ROCKO_APP_DIR"]).resolve()
    entrypoint = (app_dir / os.environ["ROCKO_APP_ENTRYPOINT"]).resolve()
    if app_dir not in entrypoint.parents:
        raise RuntimeError("entrypoint escapes app directory")
    src_dir = str((app_dir / "src").resolve())
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    overlay_site = os.environ.get("ROCKO_APP_OVERLAY_SITE", "").strip()
    if overlay_site and overlay_site not in sys.path:
        sys.path.append(overlay_site)
    _add_paths_from_file(os.environ.get("ROCKO_APP_SHARED_PTH", ""))

    raw_line = sys.stdin.readline()
    if not raw_line:
        raise RuntimeError("missing invocation request on stdin")
    req = json.loads(raw_line)
    job_id = str(req.get("job_id") or "")
    tool = str(req.get("tool") or "")
    arguments = req.get("arguments") or {}

    spec = importlib.util.spec_from_file_location("rocko_app_entry", str(entrypoint))
    if spec is None or spec.loader is None:
        raise RuntimeError("unable to load app entrypoint")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    invoke_fn = getattr(mod, "invoke", None)
    if not callable(invoke_fn):
        raise RuntimeError("app entrypoint must define callable invoke(tool, arguments, context)")
    def _report_progress(percent: float, message: str = "") -> None:
        try:
            pct = max(0.0, min(100.0, float(percent)))
        except (TypeError, ValueError):
            pct = 0.0
        ev = {
            "protocol": 1,
            "job_id": job_id,
            "type": "progress",
            "percent": round(pct, 2),
            "message": str(message or "")[:240],
        }
        sys.stdout.write(json.dumps(ev, separators=(",", ":"), ensure_ascii=False) + "\n")
        sys.stdout.flush()

    db_path_raw = os.environ.get("ROCKO_APP_DB_PATH", "").strip()
    if db_path_raw:
        data_dir = str(Path(db_path_raw).resolve().parent)
    else:
        data_dir = str((app_dir / "data").resolve())
    allowed_roots = [data_dir]
    state_root_raw = os.environ.get("AR_STATE_ROOT", "").strip()
    ws_dir = (
        Path(state_root_raw) / "workspaces"
        if state_root_raw
        else Path(data_dir).parent.parent.parent / "workspaces"
    )
    try:
        if ws_dir.is_dir():
            ws_resolved = str(ws_dir.resolve())
            if ws_resolved not in allowed_roots:
                allowed_roots.append(ws_resolved)
    except OSError:
        pass

    ctx = {
        "app_id": os.environ.get("ROCKO_APP_ID", ""),
        "db_path": db_path_raw,
        "data_dir": data_dir,
        "workspace_dir": data_dir,
        "allowed_roots": allowed_roots,
        "read_only": os.environ.get("ROCKO_APP_READ_ONLY", "0") == "1",
        "job_id": job_id,
        "gpu_device": os.environ.get("ROCKO_APP_GPU_DEVICE", "") or None,
        "gpu_uuid": os.environ.get("ROCKO_APP_GPU_UUID", "") or None,
        "gpu_lease_id": os.environ.get("ROCKO_APP_GPU_LEASE_ID", "") or None,
        "report_progress": _report_progress,
    }
    result = invoke_fn(tool, arguments, ctx)
    out = {"protocol": 1, "job_id": job_id, "ok": True, "result": result}
    sys.stdout.write(json.dumps(out, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        err = {
            "protocol": 1,
            "job_id": os.environ.get("ROCKO_APP_JOB_ID", ""),
            "ok": False,
            "error": {"code": "apps.tool_error", "message": str(exc)[:500]},
        }
        sys.stdout.write(json.dumps(err, separators=(",", ":"), ensure_ascii=False) + "\n")
        sys.stdout.flush()
        raise SystemExit(0)
""".strip()


@dataclass(frozen=True)
class ComponentResolution:
    installed: tuple[dict[str, Any], ...]
    missing: tuple[dict[str, Any], ...]
    shared_site_paths: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "installed_components": list(self.installed),
            "missing_components": list(self.missing),
            "shared_site_paths": list(self.shared_site_paths),
            "all_components_ready": len(self.missing) == 0,
        }


def _venv_python_path(venv_dir: Path) -> Path:
    if os.name == "nt":
        cand = venv_dir / "Scripts" / "python.exe"
        if cand.exists():
            return cand
    return venv_dir / "bin" / "python"


def _venv_site_packages(venv_dir: Path) -> Path | None:
    if os.name == "nt":
        cand = venv_dir / "Lib" / "site-packages"
        return cand if cand.is_dir() else None
    lib_dir = venv_dir / "lib"
    if lib_dir.is_dir():
        for child in sorted(lib_dir.iterdir()):
            sp = child / "site-packages"
            if sp.is_dir():
                return sp
    return None


def _installed_packages_in_paths(search_paths: tuple[str, ...]) -> dict[str, str]:
    """Return {normalized_dist_name: exact_version} visible in the given site paths."""
    if not search_paths:
        return {}
    found: dict[str, str] = {}
    for dist in importlib.metadata.distributions(path=list(search_paths)):
        name = dist.metadata.get("Name")
        version = dist.version
        if name and version:
            found[normalize_distribution_name(name)] = version
    return found


class RockoAppsRuntimeResolver:
    """Resolves 3-tier shared Rocko components and isolated Tier 2 .venv overlays."""

    def __init__(
        self,
        *,
        state_root: Path | None = None,
        component_state: Any | None = None,
        shared_site_paths: tuple[str, ...] | None = None,
        pip_runner: Callable[[list[str], dict[str, str]], None] | None = None,
        python_interpreters_root: Path | None = None,
        python_resolver: Callable[[str, bool, Path], tuple[Path, str, bool]] | None = None,
    ) -> None:
        self.state_root = state_root
        self.component_state = component_state
        self._explicit_shared_site_paths = shared_site_paths
        self._pip_runner = pip_runner
        self._python_interpreters_root = python_interpreters_root
        self._python_resolver = python_resolver

    @property
    def python_interpreters_root(self) -> Path:
        if self._python_interpreters_root is not None:
            return self._python_interpreters_root
        if self.state_root is not None:
            return self.state_root / "apps" / ".runtimes" / "python"
        return Path.cwd() / ".rocko_python_runtimes"

    def resolve_python_interpreter(
        self,
        requested_version: str,
        *,
        allow_install: bool,
        cache_dir: Path,
        strict_version: bool = False,
    ) -> tuple[Path, str, bool]:
        """Resolve a per-app Python interpreter strictly under E:/state_root when managed.

        Returns (python_executable, resolved_version, matches_host_minor).
        """
        if self._python_resolver is not None:
            return self._python_resolver(requested_version, allow_install, cache_dir)
        parts = requested_version.split(".")
        req_major, req_minor = int(parts[0]), int(parts[1])
        host_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        if (req_major, req_minor) == (sys.version_info.major, sys.version_info.minor):
            return Path(sys.executable), host_ver, True

        # 1. Look inside managed per-app Python runtimes on the portable drive
        runtimes_root = self.python_interpreters_root
        minor_tag = f"{req_major}.{req_minor}"
        if runtimes_root.is_dir():
            for cand_rel in (
                f"{minor_tag}/bin/python",
                f"{minor_tag}/bin/python{minor_tag}",
                f"{minor_tag}/python.exe",
                f"cpython-{requested_version}/bin/python",
                f"cpython-{requested_version}/python.exe",
            ):
                cand = runtimes_root / cand_rel
                if cand.is_file():
                    return cand, requested_version, False
            for child in sorted(runtimes_root.iterdir()):
                if child.is_dir() and (minor_tag in child.name):
                    for bin_rel in ("bin/python3", "bin/python", "python.exe"):
                        cand = child / bin_rel
                        if cand.is_file():
                            return cand, requested_version, False

        # 2. Check existing interpreter on PATH (e.g. python3.11 / python3.12)
        for name in (f"python{minor_tag}", f"python{req_major}.{req_minor}"):
            found = shutil.which(name)
            if found:
                return Path(found), requested_version, False

        # 3. Provision managed interpreter via uv strictly into state_root/apps/.runtimes/python
        uv_bin = shutil.which("uv")
        if allow_install and uv_bin:
            runtimes_root.mkdir(parents=True, exist_ok=True)
            cache_dir.mkdir(parents=True, exist_ok=True)
            uv_env = _forward_tool_env(
                {
                    "PATH": os.environ.get("PATH", ""),
                    "UV_PYTHON_INSTALL_DIR": str(runtimes_root.resolve()),
                    "UV_CACHE_DIR": str(cache_dir.resolve()),
                    "TEMP": str(cache_dir.resolve()),
                    "TMP": str(cache_dir.resolve()),
                    "TMPDIR": str(cache_dir.resolve()),
                }
            )
            inst = subprocess.run(
                [uv_bin, "python", "install", requested_version],
                env=uv_env,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            if inst.returncode == 0:
                finder = subprocess.run(
                    [uv_bin, "python", "find", "--no-project", requested_version],
                    env=uv_env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                if finder.returncode == 0:
                    found_path = Path(finder.stdout.strip().splitlines()[-1].strip())
                    if found_path.is_file():
                        return found_path, requested_version, False

        if not strict_version:
            return Path(sys.executable), host_ver, True
        raise RockoAppError(
            "apps.python_version_unavailable",
            f"Requested Python {requested_version} is not installed under {runtimes_root} (and uv auto-install is unavailable). "
            f"Install Python {minor_tag} or switch python.version to host {host_ver}.",
            status=409,
        )

    def _discover_installed_component_map(self) -> dict[str, dict[str, Any]]:
        """Read installed optional components without creating storage."""
        installed: dict[str, dict[str, Any]] = {}
        if self.component_state is not None:
            try:
                obs = self.component_state.observe()
                records = getattr(obs, "components", None)
                if isinstance(records, Mapping):
                    for cid, rec in records.items():
                        status = (
                            rec.get("status")
                            if isinstance(rec, Mapping)
                            else getattr(rec, "status", "")
                        )
                        if str(status).lower() in {"installed", "ready", "enabled"}:
                            installed[str(cid)] = {
                                "component_id": str(cid),
                                "status": str(status),
                                "version": (
                                    rec.get("version")
                                    if isinstance(rec, Mapping)
                                    else getattr(rec, "version", None)
                                ),
                            }
            except Exception:
                pass
        if not installed and self.state_root is not None:
            state_file = self.state_root / "components" / "installed-state.json"
            if state_file.is_file():
                try:
                    raw = json.loads(state_file.read_text(encoding="utf-8"))
                    comps = raw.get("components") if isinstance(raw, Mapping) else None
                    if isinstance(comps, Mapping):
                        for cid, rec in comps.items():
                            if isinstance(rec, Mapping) and str(rec.get("status", "")).lower() in {
                                "installed",
                                "ready",
                                "enabled",
                            }:
                                installed[str(cid)] = {
                                    "component_id": str(cid),
                                    "status": str(rec.get("status")),
                                    "version": rec.get("version"),
                                }
                except Exception:
                    pass
        return installed

    def _discover_shared_python_env_paths(self) -> tuple[str, ...]:
        """Resolve Core's active shared Python/PyTorch runtime site-packages under components/runtime/.python-env."""
        candidates: list[str] = []

        def _add(path: Path) -> None:
            if path.is_dir():
                resolved = str(path.resolve())
                if resolved not in candidates:
                    candidates.append(resolved)

        if self.state_root is not None:
            py_env_root = self.state_root / "components" / "runtime" / ".python-env"
            selected_file = py_env_root / "selected.json"
            if selected_file.is_file():
                try:
                    sel = json.loads(selected_file.read_text(encoding="utf-8"))
                    env_id = (
                        str(sel.get("environment") or "").strip()
                        if isinstance(sel, Mapping)
                        else ""
                    )
                    if (
                        env_id
                        and "/" not in env_id
                        and "\\" not in env_id
                        and env_id not in {".", ".."}
                    ):
                        env_dir = py_env_root / env_id
                        lib_dir = env_dir / "lib"
                        if lib_dir.is_dir():
                            py_sites = [
                                p
                                for p in sorted(lib_dir.glob("python*/site-packages"))
                                if p.is_dir()
                            ]
                            if py_sites:
                                for sp in py_sites:
                                    _add(sp)
                            else:
                                _add(lib_dir)
                        _add(env_dir / "Lib" / "site-packages")
                except Exception:
                    pass
        return tuple(candidates)

    def _discover_shared_site_paths(self) -> tuple[str, ...]:
        if self._explicit_shared_site_paths is not None:
            return tuple(
                str(Path(p).resolve())
                for p in self._explicit_shared_site_paths
                if Path(p).is_dir()
            )
        candidates: list[str] = list(self._discover_shared_python_env_paths())

        def _add(path: Path) -> None:
            if path.is_dir():
                resolved = str(path.resolve())
                if resolved not in candidates:
                    candidates.append(resolved)

        if self.state_root is not None:
            comp_root = self.state_root / "components"
            if comp_root.is_dir():
                # Shallow, bounded check for component-local site-packages (never rglob caches/envs)
                skip_top = {"runtime", "transactions", "comfyui", "cache", "tmp"}
                for child in sorted(comp_root.iterdir()):
                    if not child.is_dir() or child.is_symlink() or child.name.startswith(".") or child.name in skip_top:
                        continue
                    _add(child / "site-packages")
                    _add(child / "Lib" / "site-packages")
                    _add(child / ".venv" / "Lib" / "site-packages")
                    for lib_parent in (child / "lib", child / ".venv" / "lib"):
                        if lib_parent.is_dir():
                            for py_dir in sorted(lib_parent.iterdir()):
                                if py_dir.is_dir() and py_dir.name.startswith("python"):
                                    _add(py_dir / "site-packages")
        return tuple(candidates)

    def resolve_components(
        self, manifest: RockoAppManifest, *, include_site_paths: bool = True
    ) -> ComponentResolution:
        if manifest.tier == 0 or manifest.isolate_from_shared:
            return ComponentResolution(installed=(), missing=(), shared_site_paths=())
        installed_map = self._discover_installed_component_map()
        installed_list: list[dict[str, Any]] = []
        missing_list: list[dict[str, Any]] = []
        for cid in manifest.uses_rocko_components:
            if cid in installed_map:
                installed_list.append(installed_map[cid])
            else:
                missing_list.append(
                    {
                        "component_id": cid,
                        "status": "missing",
                        "install_handoff": {
                            "workspace": "settings",
                            "tab": "components",
                            "componentId": cid,
                        },
                    }
                )
        shared_paths = (
            self._discover_shared_site_paths()
            if (include_site_paths and (installed_list or not manifest.uses_rocko_components))
            else ()
        )
        return ComponentResolution(
            installed=tuple(installed_list),
            missing=tuple(missing_list),
            shared_site_paths=shared_paths,
        )

    def provision_runtime(
        self,
        app_dir: Path,
        manifest: RockoAppManifest,
        *,
        install_packages: bool = True,
    ) -> dict[str, Any]:
        """Provision Tier 0 / Tier 1 / Tier 2 runtime metadata, shared.pth, and optional .venv."""
        rocko_dir = app_dir / ".rocko"
        cache_dir = rocko_dir / "cache"
        logs_dir = rocko_dir / "logs"
        rocko_dir.mkdir(parents=True, exist_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)
        logs_dir.mkdir(parents=True, exist_ok=True)

        resolution = self.resolve_components(manifest)
        shared_pth_path = rocko_dir / "shared.pth"

        # Tier 0: zero .venv, zero shared paths
        if manifest.tier == 0:
            if shared_pth_path.exists():
                shared_pth_path.unlink()
            lock = {
                "schema_version": 1,
                "tier": 0,
                "isolate_from_shared": False,
                "venv_created": False,
                "shared_paths": [],
                "reused_requirements": [],
                "overlay_requirements": [],
                "missing_components": [],
                "provisioned_at_ns": time.time_ns(),
            }
            (rocko_dir / "runtime.lock.json").write_text(
                json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            return lock

        # Tier 1 or Tier 2: write host-owned data-only shared.pth when sharing
        shared_paths: tuple[str, ...] = (
            () if manifest.isolate_from_shared else resolution.shared_site_paths
        )
        if shared_paths:
            shared_pth_path.write_text("\n".join(shared_paths) + "\n", encoding="utf-8")
        elif shared_pth_path.exists():
            shared_pth_path.unlink()

        if manifest.tier == 1:
            lock = {
                "schema_version": 1,
                "tier": 1,
                "python_version": manifest.python.version if manifest.python else "",
                "isolate_from_shared": False,
                "venv_created": False,
                "shared_paths": list(shared_paths),
                "installed_components": list(resolution.installed),
                "missing_components": list(resolution.missing),
                "reused_requirements": [],
                "overlay_requirements": [],
                "provisioned_at_ns": time.time_ns(),
            }
            (rocko_dir / "runtime.lock.json").write_text(
                json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            return lock

        # Tier 2: isolated .venv overlay installing ONLY extra packages not already
        # satisfied by linked shared Rocko site-packages (or full closure if isolated
        # or if the app requests a non-default Python minor version different from AR's host).
        assert manifest.python is not None
        host_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        if (
            not manifest.isolate_from_shared
            and self._python_resolver is None
            and manifest.python.version == DEFAULT_ROCKO_PYTHON_VERSION
        ):
            base_py, resolved_py_ver, matches_host_minor = Path(sys.executable), host_ver, True
        else:
            base_py, resolved_py_ver, matches_host_minor = self.resolve_python_interpreter(
                manifest.python.version,
                allow_install=install_packages,
                cache_dir=cache_dir,
                strict_version=bool(manifest.isolate_from_shared and install_packages and self._pip_runner is None),
            )
        effective_isolate = bool(manifest.isolate_from_shared or (not matches_host_minor))
        if effective_isolate:
            shared_paths = ()
            if shared_pth_path.exists():
                shared_pth_path.unlink()

        shared_pkgs = (
            {} if effective_isolate else _installed_packages_in_paths(shared_paths)
        )
        reused: list[str] = []
        to_install: list[str] = []
        for req in manifest.python.requirements:
            name, exact_ver = req.split("==", 1)
            norm = normalize_distribution_name(name)
            if not effective_isolate and shared_pkgs.get(norm) == exact_ver:
                reused.append(req)
            else:
                to_install.append(req)

        venv_dir = app_dir / ".venv"
        venv_created = False
        if to_install or effective_isolate:
            if not venv_dir.exists():
                if matches_host_minor:
                    builder = venv.EnvBuilder(
                        system_site_packages=False,
                        clear=False,
                        symlinks=(os.name != "nt"),
                        with_pip=install_packages and bool(to_install),
                    )
                    builder.create(str(venv_dir))
                else:
                    venv_cmd = [str(base_py), "-m", "venv"]
                    if not (install_packages and bool(to_install)):
                        venv_cmd.append("--without-pip")
                    venv_cmd.append(str(venv_dir))
                    venv_env = _forward_tool_env(
                        {
                            "PATH": os.environ.get("PATH", ""),
                            "TEMP": str(cache_dir),
                            "TMP": str(cache_dir),
                            "TMPDIR": str(cache_dir),
                            "PYTHONDONTWRITEBYTECODE": "1",
                        }
                    )
                    vproc = subprocess.run(
                        venv_cmd,
                        env=venv_env,
                        capture_output=True,
                        text=True,
                        timeout=120,
                        check=False,
                    )
                    if vproc.returncode != 0:
                        raise RockoAppError(
                            "apps.venv_create_failed",
                            f"Failed to create Python {resolved_py_ver} .venv: {(vproc.stderr or vproc.stdout).strip()[:400]}",
                            status=500,
                        )
                venv_created = True
            if install_packages and to_install:
                vpy = _venv_python_path(venv_dir)
                pip_cmd = [
                    str(vpy),
                    "-m",
                    "pip",
                    "install",
                    "--no-input",
                    "--disable-pip-version-check",
                ]
                if not manifest.python.allow_source_builds:
                    pip_cmd.append("--only-binary=:all:")
                pip_cmd.extend(["--cache-dir", str(cache_dir), *to_install])
                pip_env = _forward_tool_env(
                    {
                        "PATH": os.environ.get("PATH", ""),
                        "TEMP": str(cache_dir),
                        "TMP": str(cache_dir),
                        "TMPDIR": str(cache_dir),
                        "PIP_CACHE_DIR": str(cache_dir),
                        "PYTHONDONTWRITEBYTECODE": "1",
                    }
                )
                if self._pip_runner is not None:
                    self._pip_runner(pip_cmd, pip_env)
                else:
                    proc = subprocess.run(
                        pip_cmd,
                        env=pip_env,
                        capture_output=True,
                        text=True,
                        timeout=300,
                        check=False,
                    )
                    if proc.returncode != 0:
                        raise RockoAppError(
                            "apps.venv_install_failed",
                            f"Failed to install Tier 2 overlay packages: {(proc.stderr or proc.stdout).strip()[:400]}",
                            status=500,
                        )

        lock = {
            "schema_version": 1,
            "tier": 2,
            "python_version": manifest.python.version,
            "resolved_python_version": resolved_py_ver,
            "resolved_python_path": str(base_py),
            "cross_python_isolated": not matches_host_minor,
            "allow_source_builds": manifest.python.allow_source_builds,
            "isolate_from_shared": effective_isolate,
            "venv_created": venv_created or venv_dir.is_dir(),
            "venv_path": ".venv" if venv_dir.is_dir() else None,
            "shared_paths": list(shared_paths),
            "installed_components": list(resolution.installed),
            "missing_components": list(resolution.missing),
            "reused_requirements": reused,
            "overlay_requirements": to_install,
            "shared_pth_sha256": (
                hashlib.sha256(shared_pth_path.read_bytes()).hexdigest()
                if shared_pth_path.is_file()
                else None
            ),
            "provisioned_at_ns": time.time_ns(),
        }
        (rocko_dir / "runtime.lock.json").write_text(
            json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return lock

    def build_python_launch(
        self,
        app_dir: Path,
        manifest: RockoAppManifest,
        *,
        db_path: Path,
        job_id: str,
        read_only: bool,
        gpu_device: str | None = None,
        gpu_lease_id: str | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Build bounded `python -I -B` command and clean env for Tier 1/2 tool execution."""
        if manifest.python is None:
            raise RockoAppError("apps.invalid_request", "App has no Python runtime")
        venv_dir = app_dir / ".venv"
        py_exec = _venv_python_path(venv_dir) if (manifest.tier == 2 and venv_dir.is_dir()) else Path(sys.executable)
        if not py_exec.is_file():
            py_exec = Path(sys.executable)
        overlay_site = _venv_site_packages(venv_dir) if (manifest.tier == 2 and venv_dir.is_dir()) else None
        shared_pth = app_dir / ".rocko" / "shared.pth"
        tmp_dir = app_dir / ".rocko" / "cache"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        resolved_tmp = str(tmp_dir.resolve())
        shared_py_env_paths = self._discover_shared_python_env_paths()
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": resolved_tmp,
            "TMPDIR": resolved_tmp,
            "TEMP": resolved_tmp,
            "TMP": resolved_tmp,
            "XDG_CACHE_HOME": resolved_tmp,
            "PIP_CACHE_DIR": resolved_tmp,
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "ROCKO_APP_ID": manifest.app_id,
            "ROCKO_APP_DIR": str(app_dir.resolve()),
            "ROCKO_APP_ENTRYPOINT": manifest.python.entrypoint,
            "ROCKO_APP_DB_PATH": str(db_path.resolve()),
            "ROCKO_APP_READ_ONLY": "1" if read_only else "0",
            "ROCKO_APP_JOB_ID": job_id,
            "ROCKO_APP_OVERLAY_SITE": str(overlay_site.resolve()) if overlay_site else "",
            "ROCKO_APP_SHARED_PTH": (
                str(shared_pth.resolve())
                if (not manifest.isolate_from_shared and shared_pth.is_file())
                else ""
            ),
        }
        if self.state_root is not None:
            env["AR_STATE_ROOT"] = str(self.state_root.resolve())
        elif os.environ.get("AR_STATE_ROOT"):
            env["AR_STATE_ROOT"] = os.environ["AR_STATE_ROOT"]
        for cache_key in ("AR_CACHE_ROOT", "AR_MODEL_ROOT", "HF_HOME", "TORCH_HOME"):
            val = os.environ.get(cache_key, "").strip()
            if val:
                env[cache_key] = val
        if "HF_HOME" not in env:
            env["HF_HOME"] = str(
                (self.state_root / "models" / "hub").resolve()
                if self.state_root is not None
                else (tmp_dir / "hf").resolve()
            )
        if "TORCH_HOME" not in env:
            env["TORCH_HOME"] = str(
                (self.state_root / "models" / "torch").resolve()
                if self.state_root is not None
                else (tmp_dir / "torch").resolve()
            )
        if os.name == "nt":
            env["USERPROFILE"] = resolved_tmp
            env["LOCALAPPDATA"] = resolved_tmp
            env["APPDATA"] = resolved_tmp
            for win_key in ("SYSTEMROOT", "COMSPEC"):
                win_val = os.environ.get(win_key, "").strip()
                if win_val:
                    env[win_key] = win_val
        if shared_py_env_paths:
            env["ROCKO_SHARED_PYTHON_SITE_PATHS"] = os.pathsep.join(shared_py_env_paths)
        if not manifest.isolate_from_shared:
            py_entries: list[str] = []
            if overlay_site:
                py_entries.append(str(overlay_site.resolve()))
            if shared_pth.is_file():
                try:
                    for raw_line in shared_pth.read_text(encoding="utf-8").splitlines():
                        entry = raw_line.strip()
                        if entry and not entry.startswith("#") and not entry.startswith("import "):
                            if entry not in py_entries:
                                py_entries.append(entry)
                except OSError:
                    pass
            for sp in shared_py_env_paths:
                if sp not in py_entries:
                    py_entries.append(sp)
            if py_entries:
                env["PYTHONPATH"] = os.pathsep.join(py_entries)
        if gpu_device:
            raw_gpu = str(gpu_device).strip()
            if raw_gpu.lower() == "cpu":
                env["ROCKO_APP_GPU_DEVICE"] = "cpu"
            else:
                # Isolate the leased GPU via CUDA_VISIBLE_DEVICES and expose logical cuda:0
                # so PyTorch torch.device(os.environ["ROCKO_APP_GPU_DEVICE"]) works cleanly.
                cuda_vis = raw_gpu.removeprefix("cuda:").strip()
                if cuda_vis:
                    env["CUDA_VISIBLE_DEVICES"] = cuda_vis
                    env["ROCKO_APP_GPU_DEVICE"] = "cuda:0"
                    env["ROCKO_APP_GPU_UUID"] = cuda_vis
                else:
                    env["ROCKO_APP_GPU_DEVICE"] = raw_gpu
        if gpu_lease_id:
            env["ROCKO_APP_GPU_LEASE_ID"] = str(gpu_lease_id)
        cmd = [str(py_exec), "-I", "-B", "-c", _APP_BOOTSTRAP_CODE]
        return cmd, env


__all__ = ["ComponentResolution", "RockoAppsRuntimeResolver"]
