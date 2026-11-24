"""Early portable-process environment redirection with no app-module dependencies."""
from __future__ import annotations

import os
from pathlib import Path


def redirect_portable_process_environment() -> None:
    """Keep Python and child-process mutable profile paths on the portable volume."""

    portable_raw = str(os.environ.get("VME_PORTABLE_ROOT") or "").strip()
    data_raw = str(os.environ.get("VME_DATA_DIR") or "").strip()
    if not portable_raw or not data_raw:
        return
    portable_root = Path(portable_raw).resolve()
    data_root = Path(data_raw).resolve()
    if os.name == "nt" and portable_root.drive.casefold() != data_root.drive.casefold():
        raise RuntimeError("portable app and mutable data roots must remain on the same drive")
    profile_root = data_root / "state" / "portable-profile"
    run_temp = data_root / "run" / "temp"
    paths = {
        "HOME": profile_root / "home",
        "USERPROFILE": profile_root / "home",
        "LOCALAPPDATA": profile_root / "local-app-data",
        "APPDATA": profile_root / "app-data",
        "TEMP": run_temp,
        "TMP": run_temp,
        "TMPDIR": run_temp,
        "XDG_CONFIG_HOME": profile_root / "xdg-config",
        "XDG_CACHE_HOME": profile_root / "xdg-cache",
        "XDG_DATA_HOME": profile_root / "xdg-data",
        "PIP_CACHE_DIR": profile_root / "caches" / "pip",
        "PYTHONPYCACHEPREFIX": profile_root / "caches" / "python-bytecode",
        "PYTHONUSERBASE": profile_root / "python-user",
        "UV_CACHE_DIR": profile_root / "caches" / "uv",
        "HF_HOME": profile_root / "caches" / "huggingface",
        "TORCH_HOME": profile_root / "caches" / "torch",
        "MPLCONFIGDIR": profile_root / "caches" / "matplotlib",
        "NUMBA_CACHE_DIR": profile_root / "caches" / "numba",
        "CUDA_CACHE_PATH": profile_root / "caches" / "cuda",
        "DOTNET_CLI_HOME": profile_root / "dotnet-home",
        "NUGET_PACKAGES": profile_root / "caches" / "nuget",
        "NPM_CONFIG_CACHE": profile_root / "caches" / "npm",
        "CARGO_HOME": profile_root / "cargo-home",
        "RUSTUP_HOME": profile_root / "rustup-home",
        "GRADLE_USER_HOME": profile_root / "gradle-home",
        "GOPATH": profile_root / "go-home",
        "XDG_RUNTIME_DIR": data_root / "run" / "xdg-runtime",
        "VME_DISCOVERY_DIR": data_root / "state" / "discovery",
    }
    for path in set(paths.values()):
        path.mkdir(parents=True, exist_ok=True)
    for name, path in paths.items():
        os.environ[name] = str(path)
    drive, tail = os.path.splitdrive(str(paths["USERPROFILE"]))
    if drive:
        os.environ["HOMEDRIVE"] = drive
        os.environ["HOMEPATH"] = tail or "\\"
