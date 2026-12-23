"""3-tier shared-base + isolated-.venv overlay resolver for Rocko Apps v1."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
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
    ctx = {
        "app_id": os.environ.get("ROCKO_APP_ID", ""),
        "db_path": os.environ.get("ROCKO_APP_DB_PATH", ""),
        "read_only": os.environ.get("ROCKO_APP_READ_ONLY", "0") == "1",
        "job_id": job_id,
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
    ) -> None:
        self.state_root = state_root
        self.component_state = component_state
        self._explicit_shared_site_paths = shared_site_paths
        self._pip_runner = pip_runner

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

    def _discover_shared_site_paths(self) -> tuple[str, ...]:
        if self._explicit_shared_site_paths is not None:
            return tuple(
                str(Path(p).resolve())
                for p in self._explicit_shared_site_paths
                if Path(p).is_dir()
            )
        candidates: list[str] = []
        if self.state_root is not None:
            comp_root = self.state_root / "components"
            if comp_root.is_dir():
                for child in sorted(comp_root.rglob("site-packages")):
                    if child.is_dir():
                        resolved = str(child.resolve())
                        if resolved not in candidates:
                            candidates.append(resolved)
        return tuple(candidates)

    def resolve_components(self, manifest: RockoAppManifest) -> ComponentResolution:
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
        shared_paths = self._discover_shared_site_paths() if installed_list else ()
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
        # satisfied by linked shared Rocko site-packages (or full closure if isolated).
        assert manifest.python is not None
        shared_pkgs = (
            {} if manifest.isolate_from_shared else _installed_packages_in_paths(shared_paths)
        )
        reused: list[str] = []
        to_install: list[str] = []
        for req in manifest.python.requirements:
            name, exact_ver = req.split("==", 1)
            norm = normalize_distribution_name(name)
            if not manifest.isolate_from_shared and shared_pkgs.get(norm) == exact_ver:
                reused.append(req)
            else:
                to_install.append(req)

        venv_dir = app_dir / ".venv"
        venv_created = False
        if to_install or manifest.isolate_from_shared:
            if not venv_dir.exists():
                builder = venv.EnvBuilder(
                    system_site_packages=False,
                    clear=False,
                    symlinks=(os.name != "nt"),
                    with_pip=install_packages and bool(to_install),
                )
                builder.create(str(venv_dir))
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
                    "--only-binary=:all:",
                    "--cache-dir",
                    str(cache_dir),
                    *to_install,
                ]
                pip_env = {
                    "PATH": os.environ.get("PATH", ""),
                    "TEMP": str(cache_dir),
                    "TMP": str(cache_dir),
                    "TMPDIR": str(cache_dir),
                    "PIP_CACHE_DIR": str(cache_dir),
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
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
            "isolate_from_shared": manifest.isolate_from_shared,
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
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(tmp_dir),
            "TMPDIR": str(tmp_dir),
            "TEMP": str(tmp_dir),
            "TMP": str(tmp_dir),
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
        cmd = [str(py_exec), "-I", "-B", "-c", _APP_BOOTSTRAP_CODE]
        return cmd, env


__all__ = ["ComponentResolution", "RockoAppsRuntimeResolver"]
