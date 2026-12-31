"""Opt-in discovery of a Playwright runtime installed beside AR, outside its own Python.

Layout under <component root>/browser-control: runtime.json, site-packages/, browsers/ (Playwright's usual browser
folders) and an optional lib/ of extra shared libraries. Discovery only does stat calls and small reads: it imports
nothing, launches nothing, uses no network and leaves sys.path alone. Only start_playwright() changes the process."""

from __future__ import annotations

import importlib.metadata
import json
import os
import stat
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .python_environment_use import component_root

COMPONENT_ID = "tools.browser-control"
PLAYWRIGHT_VERSION = "1.60.0"
CHROMIUM_REVISION = "1223"
NOT_OPTED_IN = "no isolated browser runtime is set up"
_MANIFEST = {
    "schema_version": 1,
    "component_id": COMPONENT_ID,
    "playwright": PLAYWRIGHT_VERSION,
    "chromium_revision": CHROMIUM_REVISION,
}
_MANIFEST_MAXIMUM_BYTES = 4 * 1024
_REGISTRY_MAXIMUM_BYTES = 512 * 1024
_LOCK = threading.Lock()
_appended_site: str | None = None


@dataclass(frozen=True)
class IsolatedBrowserRuntime:
    root: Path
    site_packages: Path
    browsers: Path
    lib: Path | None
    playwright_version: str
    chromium: str | None
    headless_shell: str | None
    ffmpeg: str | None


class _Refused(Exception):
    pass


def _checked(path: Path, *, directory: bool, label: str, executable: bool = False) -> os.stat_result:
    try:
        observed = path.lstat()
    except OSError:
        raise _Refused(f"{label} is missing") from None
    wanted = stat.S_ISDIR if directory else stat.S_ISREG
    if not wanted(observed.st_mode):
        raise _Refused(f"{label} is a link or not a {'folder' if directory else 'file'}")
    if executable and os.name != "nt" and not observed.st_mode & 0o111:
        raise _Refused(f"{label} is not executable")
    return observed


def _private(observed: os.stat_result, label: str) -> None:
    # Windows mode bits do not describe who may write.
    if os.name != "nt" and observed.st_mode & 0o022:
        raise _Refused(f"{label} is writable by group or others")


def _small_json(path: Path, maximum: int, label: str) -> Any:
    if _checked(path, directory=False, label=label).st_size > maximum:
        raise _Refused(f"{label} is too large")
    try:
        with path.open("rb") as handle:
            return json.loads(handle.read(maximum + 1))
    except (OSError, ValueError, RecursionError):
        raise _Refused(f"{label} can't be read as JSON") from None


def _optional_executable(browsers: Path, folder: str, relatives: tuple[str, ...]) -> str | None:
    for relative in relatives:
        current = browsers / folder
        try:
            parts = Path(relative).parts
            _checked(current, directory=True, label=folder)
            for part in parts[:-1]:
                current = current / part
                _checked(current, directory=True, label=part)
            current = current / parts[-1]
            _checked(current, directory=False, label=parts[-1], executable=True)
        except _Refused:
            continue
        return os.fspath(current.resolve())
    return None


def _inspect(root: Path) -> IsolatedBrowserRuntime:
    manifest_path = root / "runtime.json"
    if not os.path.lexists(manifest_path):
        raise _Refused(NOT_OPTED_IN)
    _private(_checked(root, directory=True, label="the runtime folder"), "the runtime folder")
    _private(_checked(manifest_path, directory=False, label="runtime.json"), "runtime.json")
    manifest = _small_json(manifest_path, _MANIFEST_MAXIMUM_BYTES, "runtime.json")
    if (not isinstance(manifest, dict) or manifest != _MANIFEST
            or type(manifest["schema_version"]) is not int):
        raise _Refused(f"runtime.json must name exactly Playwright {PLAYWRIGHT_VERSION} "
                       f"and Chromium {CHROMIUM_REVISION}")

    site = root / "site-packages"
    browsers = root / "browsers"
    package = site / "playwright"
    driver = package / "driver"
    for folder in (site, browsers, package, driver, driver / "package", site / "pyee", site / "greenlet"):
        _checked(folder, directory=True, label=folder.relative_to(root).as_posix())
    _checked(site / "typing_extensions.py", directory=False, label="typing_extensions.py")
    lib: Path | None = root / "lib"
    if os.path.lexists(lib):
        _checked(lib, directory=True, label="lib")
    else:
        lib = None

    versions = [item.version for item in importlib.metadata.distributions(path=[os.fspath(site)])
                if str(item.metadata["Name"]).lower() == "playwright"]
    if versions != [PLAYWRIGHT_VERSION]:
        raise _Refused(f"site-packages does not hold exactly Playwright {PLAYWRIGHT_VERSION}")
    # site-packages is only appended to sys.path, so another Playwright in AR's Python would win the import.
    try:
        own_version = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:
        own_version = None
    if own_version not in (None, PLAYWRIGHT_VERSION):
        raise _Refused(f"AR's Python already has Playwright {own_version}, which would be loaded instead")

    registry = _small_json(driver / "package" / "browsers.json", _REGISTRY_MAXIMUM_BYTES, "browsers.json")
    entries = registry.get("browsers") if isinstance(registry, dict) else None
    revisions = {
        entry["name"]: entry["revision"]
        for entry in (entries if isinstance(entries, list) else ())
        if isinstance(entry, dict) and isinstance(entry.get("name"), str)
        and isinstance(entry.get("revision"), str) and entry["revision"].isdecimal()
    }
    if revisions.get("chromium") != CHROMIUM_REVISION or revisions.get(
            "chromium-headless-shell", CHROMIUM_REVISION) != CHROMIUM_REVISION:
        raise _Refused("the Chromium revision does not match Playwright's browsers.json")

    _checked(driver / ("node.exe" if os.name == "nt" else "node"), directory=False,
             label="Playwright's node driver", executable=True)
    chromium = _optional_executable(browsers, f"chromium-{CHROMIUM_REVISION}", (
        "chrome-linux64/chrome", "chrome-linux/chrome", "chrome-win/chrome.exe",
        "chrome-mac/Chromium.app/Contents/MacOS/Chromium"))
    shell = _optional_executable(browsers, f"chromium_headless_shell-{CHROMIUM_REVISION}", (
        "chrome-headless-shell-linux64/chrome-headless-shell",
        "chrome-headless-shell-win64/chrome-headless-shell.exe"))
    if chromium is None and shell is None:
        raise _Refused("the Chromium executable is missing")
    ffmpeg = None
    if "ffmpeg" in revisions:
        ffmpeg = _optional_executable(browsers, f"ffmpeg-{revisions['ffmpeg']}",
                                      ("ffmpeg-linux", "ffmpeg-win64.exe", "ffmpeg-mac"))
    return IsolatedBrowserRuntime(root, site, browsers, lib, PLAYWRIGHT_VERSION, chromium, shell, ffmpeg)


def discover(environ: Mapping[str, str] | None = None) -> tuple[IsolatedBrowserRuntime | None, str]:
    """(runtime, "") when a complete runtime is opted in, else (None, plain reason). Never raises."""
    try:
        return _inspect(component_root(environ) / "browser-control"), ""
    except _Refused as refused:
        reason = str(refused)
        return None, reason if reason == NOT_OPTED_IN else f"isolated browser runtime: {reason}"
    except Exception as error:
        return None, f"isolated browser runtime can't be inspected ({type(error).__name__})"


def is_loaded_from_here(origin: str | None) -> bool:
    """Whether a module origin is inside the site-packages this process appended."""
    if not _appended_site or not origin:
        return False
    root = os.path.normcase(os.path.abspath(_appended_site))
    target = os.path.normcase(os.path.abspath(origin))
    prefix = root if root.endswith(os.sep) else root + os.sep
    return target.startswith(prefix)


def start_playwright(runtime: IsolatedBrowserRuntime) -> Any:
    """Start Playwright from the isolated runtime; its driver gets the runtime's browsers folder (for ffmpeg)."""
    global _appended_site
    with _LOCK:
        site = os.fspath(runtime.site_packages)
        if site not in sys.path:
            sys.path.append(site)
        _appended_site = site
        previous = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.fspath(runtime.browsers)
        try:
            from playwright.sync_api import sync_playwright  # type: ignore

            return sync_playwright().start()
        finally:
            if previous is None:
                os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
            else:
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = previous


def launch_environment(runtime: IsolatedBrowserRuntime, base: Mapping[str, str] | None) -> dict[str, str] | None:
    """The Chromium launch env: base unchanged without lib/, else a copy with lib/ first in LD_LIBRARY_PATH."""
    if runtime.lib is None:
        return None if base is None else dict(base)
    environment = dict(os.environ if base is None else base)
    existing = environment.get("LD_LIBRARY_PATH", "")
    environment["LD_LIBRARY_PATH"] = os.fspath(runtime.lib) + (os.pathsep + existing if existing else "")
    return environment
