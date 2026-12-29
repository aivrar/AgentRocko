"""Baby step 8 (W4/W5 wiring): where this installation keeps its assembled Python environments, how a group install
builds and selects one, how a launch site starts a Python program in the selected one, and what the server needs after
a selection changes.

P5: with no selection record nothing here changes anything. launch_argv() returns the argv it was given, and the
activation does nothing until the Python set lock (agent_rocko/python_set/python-set-cp314.lock.json, package data)
is present on this installation.

Paths come from the installation, never fixed. The environments are in <components>/.python-env/ and uv's cache is
beside them in <components>/.python-env-cache/, where <components> is AR_COMPONENT_ROOT or
<AR_STATE_ROOT>/components/runtime. That folder is one of the roots the runtimes move carries (runtime_storage.TARGETS
"components"), so the two stay on one filesystem and move together.

uv comes from the same archive the five isolated-Python packs lock (uv 0.12.10, sha256 173d95a0...), one copy, one
way (F12): the payload home's store or folder; else the copy the packs already keep in their cache; else the address
the pack locks name for it, fetched with the packs' own HTTPS transport and hash-checked into the payload store.
Nothing is fetched when a good copy exists. It is unpacked once to <components>/.python-env-tools/uv-<sha256>/uv.

F15: only a launch of the image's own interpreter (or, for vLLM, the image's own console script) is ever wrapped; any
other interpreter gets its argv exactly as given, selection or not.

F13/F14: once after AR serves, the selection is brought in line with the installed components when the two differ,
and environments nothing selects or holds are removed (StartupFollow); after every successful activation too. The AR-built wheels come from the image's python-wheels folder when it has
them, otherwise from the payload home's python-wheels (the same order shared_dependency_graph uses); each is checked by
size and sha256, and uv checks it again against the lock."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import sysconfig
import tarfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterator, Mapping, Sequence

from . import group_launch, python_environment
from .optional_components import BUILT_IN_COMPONENT_OPERATION, EMPTY_COMPONENT_STATE_UPDATED_AT

ENVIRONMENTS = ".python-env"
UV_CACHE = ".python-env-cache"
TOOLS = ".python-env-tools"
# The Python set lock is package data (decision 2026-11-16): <agent_rocko>/python_set/, found from the package, so a
# source update carries it. Its presence is the switch (P5).
SET_LOCK = ("python_set", "python-set-cp314.lock.json")
_PACKAGE = Path(__file__).resolve().parent
INSTALLED_SOURCE = "/usr/local/share/agent-rocko/source"
IMAGE_PYTHON = "/usr/local/bin/python3.14"
# The uv archive the isolated-Python packs lock (config/product/component-packs/inference.*-linux-x86_64.json).
UV_ARCHIVE = ("component-pack-assets/uv-x86_64-unknown-linux-gnu.tar.gz",
              "173d95a0c32d18c896c46ba6fafbf3cf9c14ab74b033f81b76c883ef492a976b", 19339402)
UV_MEMBER = "uv-x86_64-unknown-linux-gnu/uv"
VLLM_MODULE = "vllm.entrypoints.cli.main"
# Set by a start script that starts the server through the wrapper when a selection exists. Without it a restart would
# not change the server's environment, so no restart is asked for and none is shown as needed.
SERVER_START_ENV = "AR_PYTHON_ENVIRONMENT_START"
EVENT = "python.environment"
# S1/S1b: the server's attempt mark, one small JSON file beside the selection record: the environment's name, whether
# a wrapped start is under way ("attempt"), how many wrapped starts in a row did not serve ("failures") and whether the
# follow's check allows one more try ("retry"). AR always boots: a wrapped start that did not serve is followed by an
# unwrapped one; the follow then checks the environment in full once (repairing a fault) and allows one more wrapped
# start; a second wrapped start in a row that does not serve keeps AR unwrapped for that environment until a new
# selection or a repair that rebuilt it. A wrapped start that serves removes the mark.
SERVER_ATTEMPT = ".server-start-attempt"
SERVER_IMAGE = ".server-image"  # S1c: the Linux image the server last ran wrapped or was checked under.
# F7: one activation or repair at a time. Each reads the installed state and the selection record only once it holds
# its turn, so the last selection always comes from the newest state. In <components> itself, so a P5 no-op leaves
# no .python-env folder behind.
TURN_LOCK = ".python-env.turn"


class EnvironmentUnavailable(RuntimeError):
    """A plain-words refusal: the environment is not there or not usable and could not be repaired. F9: the words may
    name a package and a count, never an absolute path or an address; AR's log carries only the code and SENTENCES."""

    def __init__(self, message: str, code: str = "unavailable") -> None:
        super().__init__(message)
        self.code = code


class SelectionUnreadable(EnvironmentUnavailable):
    """F11: a selection record is there but can't be read. A launch repairs it from the installed groups; the builder
    takes it as no selection and rewrites it when it selects."""


# F9: the fixed sentence AR's log writes for each refusal code. A row never carries a refusal's own words.
SENTENCES = {
    "lock_invalid": "The Python set lock is not one AR can use",
    "groups_unknown": "An installed component names a Python group the set lock does not have",
    "wheel_missing": "An AR-built Python package was not given to the build",
    "ar_missing": "AR's own package is not where the build looks for it",
    "python_unstartable": "The image's Python could not be started",
    "cancelled": "The Python environment step was cancelled",
    "uv_stalled": "uv made no progress and was stopped",
    "cache_other_disk": "uv's cache and the Python environments are on different disks",
    "python_mismatch": "The Python set lock is for another Python than the image's",
    "in_use": "The Python environment is damaged and in use; it is rebuilt once nothing uses it",
    "uv_failed": "uv could not sync the Python environment",
    "uv_copied": "uv copied the packages instead of linking them to its cache",
    "sitecustomize_failed": "The Python environment's start file could not be compiled",
    "record_mismatch": "The synced Python environment does not match its package records",
    "selection_unreadable": "The Python environment selection record can't be read",
    "unusable": "The selected Python environment can't be used",
    "unusable_after_repair": "The selected Python environment can't be used after one repair",
    "repairing": "The selected Python environment is being repaired",
    "repair_failed": "The selected Python environment's repair failed; launches wait for the next install or a restart",
    "wheel_absent": "An AR-built Python package is not on this installation",
    "wheel_differs": "An AR-built Python package differs from its lock",
    "wheel_unmatched": "An AR-built Python package has no matching entry in the Python graph",
    "uv_payload_off": "uv can't be fetched: the payload home is turned off",
    "uv_absent": "uv is not on this installation",
    "uv_archive_bad": "The uv archive does not hold the uv program",
    "no_state": "The installed components can't be read to repair the Python environment",
    "follow_failed": "Bringing the Python environment in line with the installed components failed; launches stay as "
                     "they were",
    "collect_failed": "Removing Python environments nothing uses failed; it is tried again after the next activation",
    "server_not_carried": "The selected Python environment did not carry AR's server twice in a row; AR starts "
                          "without it until a new selection or a repair",
    "server_checked": "The selected Python environment did not carry AR's server at its last start; AR started "
                      "without it and checked the environment",
    "server_new_image": "AR runs on a new Linux image; it started without its selected Python environment, which is "
                        "checked under this image before it carries the server",
    "server_image_checked": "The selected Python environment was checked under the new Linux image",
    "failed": "The Python environment step failed",
    "unavailable": "The Python environment is not available",
}


def sentence(refusal: BaseException) -> tuple[str, str]:
    """(code, fixed sentence) for a refusal's log row."""
    code = getattr(refusal, "code", "failed")
    return code, SENTENCES.get(code, SENTENCES["failed"])


def component_root(environ: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if environ is None else environ
    state = Path(environ.get("AR_STATE_ROOT", "/var/lib/agent-rocko"))
    return Path(environ.get("AR_COMPONENT_ROOT", str(state / "components" / "runtime")))


def environments_root(environ: Mapping[str, str] | None = None) -> Path:
    return component_root(environ) / ENVIRONMENTS


def cache_root(environ: Mapping[str, str] | None = None) -> Path:
    return component_root(environ) / UV_CACHE


def set_lock_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """The Python set lock beside this package (python_set/), or None (P5: its presence is the switch). A symlink is
    not taken. environ is accepted for the callers' uniform signature."""
    candidate = _PACKAGE.joinpath(*SET_LOCK)
    return candidate if candidate.is_file() and not candidate.is_symlink() else None


def selected_environment(environ: Mapping[str, str] | None = None) -> Path | None:
    """The selected environment's folder, or None when there is no selection record (P5). A record that is there but
    can't be read, or names no environment, raises SelectionUnreadable (F11)."""
    root = environments_root(environ)
    try:
        record = python_environment.selected(root)
    except (OSError, json.JSONDecodeError, UnicodeError) as error:
        raise SelectionUnreadable(f"the Python environment selection can't be read ({type(error).__name__})",
                                  "selection_unreadable") from None
    except ValueError:
        raise SelectionUnreadable("the Python environment selection names no environment", "selection_unreadable") from None
    if record is None:
        return None
    if not isinstance(record, dict) or not isinstance(record.get("environment"), str):
        raise SelectionUnreadable("the Python environment selection names no environment", "selection_unreadable")
    return root / record["environment"]


def environment_without_selection(base: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """F6, for a program that can run Python or a user's scripts but is not one of AR's Python workers. Outside an AR
    Python environment (no AR_PYTHON_ENVIRONMENT in the base environment; only the wrapper sets it, together with
    PYTHONPATH) this is None: the start gets exactly what it gets today (it inherits; the browser gets no env argument).
    Inside one: the base minus PYTHONPATH and AR_PYTHON_ENVIRONMENT, so it never sees the environment's packages."""
    base = os.environ if base is None else base
    if "AR_PYTHON_ENVIRONMENT" not in base:
        return None
    return {key: value for key, value in base.items() if key not in ("PYTHONPATH", "AR_PYTHON_ENVIRONMENT")}


def _use_image_packages(folder: Path, packages: Sequence[str]) -> bool:
    if not any(not (folder / "lib" / name).is_dir() for name in packages):
        return False
    image_site = Path(sysconfig.get_path("purelib"))
    return all((image_site / name).is_dir() for name in packages)


def launch_argv(argv: Sequence[str], *, module: str | None = None, environ: Mapping[str, str] | None = None,
                repair: Callable[[Path, str], None] | None = None,
                required_packages: Sequence[str] = ()) -> list[str]:
    """A launch site's argv. With no selection: argv exactly as given (P5). With one: the same program through the
    wrapper, the environment folder as an argument (so it works where the child's env is an allowlist):
        <argv[0]> -I -S <group_launch.py> <environment> <argv[1:]>
    module names a console script's module (vLLM): argv[0] is then replaced by the image interpreter and -m <module>.
    The environment is checked first; an unusable one (or an unreadable selection record, F11) is repaired once by
    repair(folder or None, code), and the selection is read and checked again; if it is still unusable the launch is
    refused in plain words (never looped)."""
    argv = [str(part) for part in argv]
    # F15: only the image's own interpreter (with module: its own console script) is ever wrapped. Any other interpreter,
    # such as an isolated runtime's, runs exactly as given: the environment holds packages for the image's Python only.
    if not (image_console_script(argv[0]) if module else image_interpreter(argv[0])):
        return argv
    try:
        folder, unreadable = selected_environment(environ), None
    except SelectionUnreadable as error:
        folder, unreadable = None, error
    if folder is None and unreadable is None:
        return argv
    try:
        if unreadable is not None:
            raise group_launch.Unusable(str(unreadable))
        group_launch.check(folder)
    except group_launch.Unusable as problem:
        code = "selection_unreadable" if unreadable is not None else "unusable"
        if repair is None:
            raise EnvironmentUnavailable(f"the selected Python environment can't be used: {problem}", code) from None
        repair(folder, code)
        try:
            folder = selected_environment(environ)
            if folder is None:
                raise group_launch.Unusable("nothing is selected")
            group_launch.check(folder)
        except (group_launch.Unusable, SelectionUnreadable) as again:
            raise EnvironmentUnavailable(f"the selected Python environment can't be used after one repair: {again}",
                                         "unusable_after_repair") from None
    if _use_image_packages(folder, required_packages):
        return argv
    wrapper = [IMAGE_PYTHON if module else argv[0], "-I", "-S", str(Path(group_launch.__file__).resolve()), str(folder)]
    return [*wrapper, "-m", module, *argv[1:]] if module else [*wrapper, *argv[1:]]


def installed_python_groups(state: Mapping[str, Any], lock: Mapping[str, Any], *,
                            include_built_ins: bool = True) -> list[str]:
    """The lock's groups that installed components name (core is always added by the builder). F17: a Python group
    (one of the graph's, or any python.* name) that an installed component names and the lock lacks refuses with
    groups_unknown, before anything is built or selected; only groups that are not Python groups (system.* and the
    like) are passed over."""
    python_groups = _graph_python_groups()
    groups, unknown = set(), set()
    for entry in (state.get("components") or {}).values():
        if isinstance(entry, Mapping) and entry.get("status") == "installed":
            if (not include_built_ins and entry.get("last_operation_id") == BUILT_IN_COMPONENT_OPERATION
                    and entry.get("updated_at") == EMPTY_COMPONENT_STATE_UPDATED_AT):
                continue
            for group in entry.get("shared_dependency_groups") or ():
                if group == python_environment.CORE_GROUP:
                    continue
                if group in lock["groups"]:
                    groups.add(group)
                elif group in python_groups or str(group).startswith("python."):
                    unknown.add(str(group))
    if unknown:
        raise EnvironmentUnavailable("installed components name Python groups the set lock does not have: "
                                     + ", ".join(sorted(unknown)), "groups_unknown")
    return sorted(groups)


def _graph_python_groups() -> frozenset[str]:
    """The shared graph's Python groups (F17); none when the graph can't be read (the python.* names still count)."""
    try:
        from .shared_dependency_graph import SharedPythonGraph
        return frozenset(SharedPythonGraph().groups)
    except Exception:
        return frozenset()


def _image_wheel(row: Mapping[str, Any]) -> Path | None:
    """An AR-built wheel already sitting in one of the installation's own python-wheels folders."""
    from sysconfig import get_path
    from . import shared_dependency_graph as graph
    relative = PurePosixPath(row["relative_path"])
    for candidate in (graph._SOURCE_ROOT.joinpath(*relative.parts),
                      Path(get_path("data"), "agent_rocko_config", "product", "python-wheels", relative.name),
                      Path(INSTALLED_SOURCE).joinpath(*relative.parts)):
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def _wheel_file(row: Mapping[str, Any]) -> Path:
    """An AR-built wheel: the image's python-wheels folder, else the payload home; checked by size and sha256."""
    from . import shared_dependency_graph as graph
    found = _image_wheel(row)
    if found is None:
        found = graph._payload_wheel(row)
    if found is None:
        raise EnvironmentUnavailable(f"the AR-built package {row['package']} is not on this installation",
                                     "wheel_absent")
    if found.stat().st_size != row["bytes"] or graph._file_sha256(found) != row["sha256"]:
        raise EnvironmentUnavailable(f"the AR-built package {row['package']} differs from its lock", "wheel_differs")
    return found


def wheel_paths(lock: Mapping[str, Any], groups: Sequence[str]) -> dict[str, Path]:
    """name -> file for every AR-built wheel the selection needs (C11: the lock names them all)."""
    from .shared_dependency_graph import SharedPythonGraph
    names = python_environment.selected_names(lock, groups)
    rows = {row["name"]: row for row in lock["packages"]}
    wanted = [name for name in names if "wheel" in rows[name]]
    if not wanted:
        return {}
    inputs = {_normal(package): row for package, row in SharedPythonGraph().wheel_inputs.items()}
    result = {}
    for name in wanted:
        row = inputs.get(_normal(name))
        if row is None or row["sha256"] != rows[name]["sha256"]:
            raise EnvironmentUnavailable(f"the AR-built package {name} has no matching entry in the Python graph",
                                         "wheel_unmatched")
        result[name] = _wheel_file(row)
    return result


def _normal(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


# F25: where the last uv_executable() on this thread had uv from: a fixed word (UV_SOURCES), never a path or address.
UV_SOURCES = ("unpacked", "store", "folder", "pack_cache", "address", "release")
_UV_FACTS = threading.local()


def uv_executable(environ: Mapping[str, str] | None = None, cancelled: Callable[[], bool] | None = None) -> Path:
    """uv, unpacked once from its locked archive (F12: one copy, one way; see _uv_archive). F25: the source word is left
    in _UV_FACTS.source for the activation's row ("unpacked" when uv was already unpacked here)."""
    _UV_FACTS.source = None
    relative, digest, size = UV_ARCHIVE
    tools = component_root(environ) / TOOLS / f"uv-{digest}"
    binary = tools / "uv"
    if binary.is_file() and not binary.is_symlink() and os.access(binary, os.X_OK):
        _UV_FACTS.source = "unpacked"
        return binary
    archive, came_from = _uv_archive(environ, cancelled)
    tools.mkdir(parents=True, exist_ok=True)
    temporary = tools / f".uv.{os.getpid()}.part"
    with tarfile.open(archive, "r:gz") as bundle:
        try:
            member = bundle.getmember(UV_MEMBER)
        except KeyError:
            member = None
        if member is None or not member.isfile():
            raise EnvironmentUnavailable("the uv archive does not hold the uv program", "uv_archive_bad")
        source = bundle.extractfile(member)
        with open(temporary, "wb") as stream:
            while chunk := source.read(1 << 20):
                stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())
    os.chmod(temporary, 0o755)
    os.replace(temporary, binary)
    _UV_FACTS.source = came_from
    return binary


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _pack_cache_copy(environ: Mapping[str, str], digest: str, size: int) -> Path | None:
    """F12: the uv archive where the packs keep it (QualifiedPackCacheProvider: <cache>/component-packs/sha256/...),
    when it is a real file of the locked size and sha256. Read in place: no second copy."""
    packs = Path(environ.get("AR_CACHE_ROOT", "/var/cache/agent-rocko")) / "component-packs"
    for candidate in (packs / "sha256" / digest[:2] / digest, packs / "sha256" / digest, packs / digest):
        try:
            if (candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size == size
                    and _file_sha256(candidate) == digest):
                return candidate
        except OSError:
            continue
    return None


def _release_url(digest: str) -> str | None:
    """F12: the https address the pack locks name for this file (no address is invented)."""
    from .component_packs import ComponentPackError, load_component_pack_locks
    try:
        locks = load_component_pack_locks()
    except (ComponentPackError, OSError, ValueError):
        return None
    for lock in sorted(locks.values(), key=lambda value: str(value.get("entry_id"))):
        for entry in lock.get("files") or ():
            uri = entry.get("source_uri") if isinstance(entry, Mapping) else None
            if entry.get("sha256") == digest and isinstance(uri, str) and uri.startswith("https://"):
                return uri
    return None


# The packs' own HTTPS transport (component_pack_acquisition); a test gives a stand-in.
def _release_downloader(hosts: Sequence[str]) -> Any:
    from .component_pack_acquisition import HttpsComponentPackDownloader
    return HttpsComponentPackDownloader(allowed_redirect_hosts=hosts)


RELEASE_TIMEOUT_SECONDS = 1800.0


def _fetch_release(home: Any, item: Any, url: str, cancelled: Callable[[], bool] | None) -> Path:
    """F12: download the pinned release with the packs' transport and redirect rule (github.com may hand over to
    release-assets.githubusercontent.com, as for a pack), size- and hash-checked, then copied into the payload store by
    the payload home itself (its lock, part file, one-link rule). The download folder is removed either way."""
    import shutil
    from urllib.parse import urlsplit
    from .component_pack_acquisition import ComponentPackBoundedSink
    host = urlsplit(url).hostname or ""
    hosts = {host, "release-assets.githubusercontent.com"} if host == "github.com" else {host}
    staging = Path(home.store_root) / f".uv-release.{os.getpid()}.{threading.get_ident()}"
    target = staging.joinpath(*PurePosixPath(item.relative).parts)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as stream:
            sink = ComponentPackBoundedSink(stream, item.size, cancellation_requested=cancelled)
            _release_downloader(sorted(hosts)).download(url, sink, expected_bytes=item.size,
                                                         timeout_seconds=RELEASE_TIMEOUT_SECONDS)
            stream.flush()
            os.fsync(stream.fileno())
        if target.stat().st_size != item.size or _file_sha256(target) != item.sha256:
            raise ValueError("the download is not the file the pack locks name")  # Never stored; uv_absent follows.
        from .payload_home import PayloadHome
        copier = PayloadHome(home.store_root, folder=staging, address=None, operation_log=home.operation_log)
        return copier.fetch(item, cancelled)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _process_exists(pid: int) -> bool:
    if pid == os.getpid():
        return True  # Another thread of this process may be downloading into it.
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # It exists and belongs to someone else.
    return True


def _remove_dead_release_staging(store_root: Path) -> list[str]:
    """F23: a release download killed mid-way leaves .uv-release.<pid>.<thread> in the payload store (its finally never
    ran). Such a folder whose process no longer exists is removed; one whose process lives is left."""
    try:
        names = os.listdir(store_root)
    except OSError:
        return []
    removed = []
    for name in names:
        parts = name.split(".")
        if len(parts) != 4 or parts[:2] != ["", "uv-release"] or not parts[2].isdigit():
            continue
        path = Path(store_root) / name
        if _process_exists(int(parts[2])) or not path.is_dir() or path.is_symlink():
            continue
        shutil.rmtree(path, ignore_errors=True)
        removed.append(name)
    return removed


class _FetchedFrom:
    """F25: hears the payload home's "fetched" row to learn which of its sources (store, folder, address) gave uv."""

    def __init__(self) -> None:
        self.source: str | None = None

    def emit(self, **row: Any) -> None:
        if row.get("event_type") == "components.payload.fetched":
            self.source = (row.get("details") or {}).get("source")


def _uv_archive(environ: Mapping[str, str] | None,
                cancelled: Callable[[], bool] | None) -> tuple[Path, str]:
    """F12, one copy, one way: (1) the payload home's store or folder (the folder copy is hashed into the store);
    (2) the copy the packs already keep in their cache, read in place; (3) the person's AR payload address, when one
    is set (a mirror or an offline installation: F12b); (4) the address the pack locks name. Fetches land in the
    payload store, hash-checked. Nothing is fetched when a good copy exists; a wrong copy is passed over. Returns the
    archive and its source word (F25)."""
    from .payload_home import PayloadFile, PayloadHome, PayloadRefused, enabled
    environ = os.environ if environ is None else environ
    relative, digest, size = UV_ARCHIVE
    if not enabled(environ):
        raise EnvironmentUnavailable("uv, the installer AR uses for Python packages, can't be fetched: the payload home "
                                     "is turned off", "uv_payload_off")
    item = PayloadFile(relative, digest, size)
    fetched_from = _FetchedFrom()
    home = PayloadHome.from_environment(environ=environ, operation_log=fetched_from)
    _remove_dead_release_staging(Path(home.store_root))  # F23: before it starts.
    if home.locate(item) is not None:
        try:
            return home.fetch(item, cancelled), fetched_from.source or "store"
        except PayloadRefused as refusal:
            if refusal.reason == "cancelled":
                raise EnvironmentUnavailable("the uv step was cancelled", "cancelled") from None
    packed = _pack_cache_copy(environ, digest, size)
    if packed is not None:
        return packed, "pack_cache"
    if home.address is not None:  # F12b: the person's address comes before the release address.
        try:
            return home.fetch(item, cancelled), fetched_from.source or "address"
        except PayloadRefused as refusal:
            if refusal.reason == "cancelled":
                raise EnvironmentUnavailable("the uv step was cancelled", "cancelled") from None
    url = _release_url(digest)
    if url is not None:
        try:
            return _fetch_release(home, item, url, cancelled), "release"
        except EnvironmentUnavailable:
            raise
        except PayloadRefused as refusal:
            if refusal.reason == "cancelled":
                raise EnvironmentUnavailable("the uv step was cancelled", "cancelled") from None
        except Exception as error:  # F9: the transport's own words can name an address; only its kind goes on.
            from .component_pack_acquisition import ComponentPackAcquisitionCancelled
            if isinstance(error, ComponentPackAcquisitionCancelled):
                raise EnvironmentUnavailable("the uv step was cancelled", "cancelled") from None
    raise EnvironmentUnavailable("uv, the installer AR uses for Python packages, is not on this installation and "
                                 "could not be fetched", "uv_absent")


def _ar_site_packages() -> Path:
    from importlib import metadata
    return Path(metadata.distribution("agent-rocko").locate_file(""))


class Activation:
    """A group install builds and selects the environment for every installed group, under the one build lock, with
    the install's cancel. Log rows carry a code and typed facts only, with a fixed sentence per code (F9): no raw uv
    line, no refusal words, no path, no address."""

    def __init__(self, *, environ: Mapping[str, str] | None = None, operation_log: Any = None,
                 restart: Callable[[], Any] | None = None, build: Callable[..., dict] = python_environment.build,
                 state: Callable[[], Mapping[str, Any]] | None = None) -> None:
        self.environ = os.environ if environ is None else environ
        self.log = operation_log
        self.restart = restart
        self.state = state  # The installed state, for a repair from the installed groups (F11).
        self._build = build

    def available_groups(self) -> dict[str, dict[str, str]]:
        """Groups this installation can build now. Stat calls only for wheels; the build still hashes them."""
        lock_path = set_lock_path(self.environ)
        if lock_path is None:
            return {}
        try:
            from .payload_home import PayloadFile, PayloadHome
            from .shared_dependency_graph import SharedPythonGraph
            lock_id, lock = python_environment.load_lock(lock_path)
            graph = SharedPythonGraph()
            home = PayloadHome.from_environment(environ=self.environ)
            uv = component_root(self.environ) / TOOLS / f"uv-{UV_ARCHIVE[1]}" / "uv"
            if home is None and not (uv.is_file() and not uv.is_symlink() and os.access(uv, os.X_OK)):
                return {}
            rows = {_normal(row["name"]): row for row in lock["packages"]}
            inputs = {_normal(name): row for name, row in graph.wheel_inputs.items()}
            checked: dict[str, bool] = {}

            def wheel_ready(name: str) -> bool:
                if name not in checked:
                    row = inputs.get(name)
                    ok = row is not None and row["sha256"] == rows[name]["sha256"]
                    if ok:
                        image = _image_wheel(row)
                        if image is not None:
                            ok = image.stat().st_size == row["bytes"]
                        else:
                            item = PayloadFile.from_product_path(row["relative_path"], row["sha256"], row["bytes"])
                            ok = home is not None and item is not None and home.state(item) != "missing"
                    checked[name] = ok
                return checked[name]

            result: dict[str, dict[str, str]] = {}
            for group, roots in graph.roots.items():
                if group not in lock["groups"]:
                    continue
                names = {_normal(name) for name in python_environment.selected_names(lock, [group])}
                if (all(_normal(n) in names and rows[_normal(n)]["version"] == v for n, v in roots.items())
                        and all(wheel_ready(n) for n in names if "wheel" in rows[n])):
                    result[group] = {
                        "ref": "sha256:" + graph.groups[group]["roots_lock_sha256"],
                        "evidence_sha256": lock_id,
                    }
            return result
        except Exception:
            return {}  # Fail closed: the existing blocker stays.

    def _row(self, stage: str, message: str, details: Mapping[str, Any], *, level: str = "info",
             outcome: str | None = None) -> None:
        if self.log is None:
            return
        try:
            self.log.emit(level=level, event_type=f"{EVENT}.{stage}", component="python-environment", message=message,
                          details=dict(details), outcome=outcome, durable=True)
        except Exception:
            pass  # A log failure never stops an install.

    def _refused(self, refusal: BaseException, facts: Mapping[str, Any]) -> None:
        code, words = sentence(refusal)
        self._row("refused", words, {**facts, "code": code}, level="warning", outcome="refused")

    @contextmanager
    def _turn(self, cancelled: Callable[[], bool] | None) -> Iterator[None]:
        """F7: hold the activation turn; the wait asks cancelled() and says once that it waits (as F2)."""
        root = component_root(self.environ)
        root.mkdir(parents=True, exist_ok=True)

        def waiting(fact: Mapping[str, Any]) -> None:
            self._row("progress", "Waiting for another Python environment step", {"stage": "waiting"})
        turn = python_environment._BuildLock(root, cancelled, waiting, name=TURN_LOCK,
                                             waiting="waiting for another Python environment step")
        try:
            turn.__enter__()
        except python_environment.EnvironmentError_ as refusal:
            self._refused(refusal, {})
            raise
        try:
            yield
        finally:
            turn.__exit__(None, None, None)

    def _selection_before(self, *, quiet: bool = False) -> str | None:
        """The selected environment's name; an unreadable record is none (F11), told once in the log."""
        try:
            record = python_environment.selected(environments_root(self.environ))
        except (OSError, ValueError):
            record = False
        if record is None:
            return None
        if not isinstance(record, dict) or not isinstance(record.get("environment"), str):
            if not quiet:
                self._row("selection", SENTENCES["selection_unreadable"] + "; it is rewritten when one is selected",
                          {"code": "selection_unreadable"}, level="warning")
            return None
        return record["environment"]

    def run(self, state: Mapping[str, Any] | Callable[[], Mapping[str, Any]], *,
            cancelled: Callable[[], bool] | None = None, groups: Sequence[str] | None = None) -> dict | None:
        """Build and select for the installed groups (or the given ones). None when this installation has no Python
        set lock (P5). state may be a callable; it is read once this activation holds its turn (F7). An install's
        activation lifts a failed repair's refusal (F8). Raises EnvironmentUnavailable or
        python_environment.EnvironmentError_ with plain words."""
        lock_path = set_lock_path(self.environ)
        if lock_path is None:
            return None
        with _REPAIRS_LOCK:
            _FAILED_REPAIRS.clear()
        try:
            with self._turn(cancelled):
                current = state() if callable(state) else state
                replaced = self._selection_before(quiet=True)
                unreadable = replaced is None and os.path.lexists(environments_root(self.environ) / python_environment.SELECTED)
                receipt = self._run_locked(lock_path, current, cancelled=cancelled, groups=groups)
                if receipt is not None and not unreadable:
                    # F14: nothing piles up after a successful activation. F19: the environment this activation
                    # replaced is left for the next round (a launch that checked it may not have its claim yet).
                    spare = (replaced,) if replaced not in (None, receipt["environment"]) else ()
                    self._collect(cancelled, spare=spare)
                return receipt
        except (EnvironmentUnavailable, python_environment.EnvironmentError_):
            raise  # Its refused row is written.
        except Exception as error:  # F24: anything else is a refusal too, with its row and the plain sentence.
            refusal = EnvironmentUnavailable(f"the Python environment step failed ({type(error).__name__})", "failed")
            self._refused(refusal, {})
            raise refusal from None

    def _collect(self, cancelled: Callable[[], bool] | None = None, spare: Sequence[str] = ()) -> list[dict] | None:
        """F14: remove the environments that are not selected and that nothing holds (an environment in use is left for
        the next round), with one row when something went: the count and the bytes given back. uv's cache is not pruned
        here. Never raises: a failure is one row with its code."""
        root = environments_root(self.environ)
        if not root.is_dir():
            return None
        try:
            removed = python_environment.collect(root, cancelled=cancelled, spare=spare)
        except python_environment.EnvironmentError_ as refusal:
            code = refusal.code if refusal.code in SENTENCES else "collect_failed"
            self._row("collect", SENTENCES[code], {"code": code}, level="warning")
            return None
        except (OSError, ValueError):  # collect() refuses on an unreadable record; the next activation rewrites it.
            self._row("collect", SENTENCES["collect_failed"], {"code": "collect_failed"}, level="warning")
            return None
        if removed:
            self._row("collect", "Removed Python environments nothing selects or uses",
                      {"removed": len(removed), "bytes_given_back": sum(row["bytes_given_back"] for row in removed)})
        return removed

    def follow(self, cancelled: Callable[[], bool] | None = None) -> dict | None:
        """F13: once after AR serves. When the set lock is present and the selection differs from the installed state
        (other groups or another lock for a chosen component, or an installed optional component needs groups, or an
        unreadable record), run this activation in its turn with the usual rows; otherwise only remove what nothing
        uses (F14). A failure leaves launches as they were and is told once (the activation's own refused row, or one
        follow_failed row)."""
        lock_path = set_lock_path(self.environ)
        if lock_path is None or self.state is None:
            return None
        try:
            if self._differs(lock_path, self.state()):
                self._row("follow", "The installed components and the selected Python environment differ; AR brings "
                          "them in line", {})
                return self.run(self.state, cancelled=cancelled)
            self._in_line()
            if environments_root(self.environ).is_dir():
                with self._turn(cancelled):
                    self._collect(cancelled)
        except (EnvironmentUnavailable, python_environment.EnvironmentError_):
            pass  # Its rows are written: refused, with the code.
        except Exception:
            self._refused(EnvironmentUnavailable("bringing the Python environment in line failed", "follow_failed"), {})
        return None

    def _in_line(self) -> None:
        """F26: the follow checked and nothing differs: one row with the selected environment's short id and its group
        count (core included; none and 0 when nothing is selected and no installed component needs a Python group)."""
        try:
            record = python_environment.selected(environments_root(self.environ))
        except (OSError, ValueError):
            record = None
        record = record if isinstance(record, dict) else {}
        name = record.get("environment")
        self._row("checked", "The Python environment is in line with the installed components",
                  {"environment": name[:16] if isinstance(name, str) else None,
                   "groups": len(record.get("groups") or ())})

    def _differs(self, lock_path: Path, state: Mapping[str, Any]) -> bool:
        lock_id, lock = python_environment.load_lock(lock_path)
        try:
            record = python_environment.selected(environments_root(self.environ))
        except (OSError, ValueError):
            return True  # F11: an unreadable record is no selection; the activation rewrites it.
        if record is not None and (not isinstance(record, dict) or not isinstance(record.get("environment"), str)):
            return True
        try:
            if not installed_python_groups(state, lock, include_built_ins=False):
                return False  # Keep any existing selection when only bundled services need its groups.
            if record is None:
                return True
            installed = installed_python_groups(state, lock)
        except EnvironmentUnavailable:
            return True  # F17: the activation refuses it with its row (groups_unknown) and changes no selection.
        return (record.get("lock") != lock_id
                or set(record.get("groups") or ()) - {python_environment.EVERYDAY_GROUP}
                != {python_environment.CORE_GROUP, *installed})

    def _run_locked(self, lock_path: Path, state: Mapping[str, Any], *, cancelled: Callable[[], bool] | None = None,
                    groups: Sequence[str] | None = None, force: bool = False, quiet: bool = False,
                    replace: bool = False) -> dict | None:
        facts: dict[str, Any] = {}
        try:
            lock_id, lock = python_environment.load_lock(lock_path)
            before = self._selection_before(quiet=quiet)
            if groups is None and not force:
                # Catalog built-ins describe bundled code. Only an optional component's Python groups
                # justify a build, or a previous selection record that needs to be repaired.
                repairing = before is None and os.path.lexists(environments_root(self.environ) / python_environment.SELECTED)
                if not repairing and not installed_python_groups(state, lock, include_built_ins=False):
                    return None
            chosen = list(groups) if groups is not None else installed_python_groups(state, lock)
            if not chosen and before is None and not force:
                return None  # P5: no installed component needs a Python group and nothing is selected.
            facts = {"groups": python_environment.environment_groups(lock, chosen), "lock": lock_id[:16]}
            self._row("start", "Building the Python environment for the installed components", facts)
            last_stage = [None]

            def progress(fact: Mapping[str, Any]) -> None:
                typed = python_environment.typed(fact)
                if typed.get("stage") != last_stage[0]:  # One row per stage, not one per package.
                    last_stage[0] = typed.get("stage")
                    self._row("progress", "Python environment build progress",
                              {key: value for key, value in typed.items() if key != "fact"})
            uv_started = time.monotonic()
            uv = uv_executable(self.environ, cancelled)
            # F25: one row when uv is in hand: where it came from (a fixed word) and the seconds it took.
            self._row("uv", "uv is ready for the Python environment build",
                      {"source": getattr(_UV_FACTS, "source", None) or "unknown",
                       "seconds": round(time.monotonic() - uv_started, 1)})
            receipt = self._build(
                environments_root(self.environ), lock_path, chosen, uv=uv,
                python=Path(IMAGE_PYTHON), wheel_dir=wheel_paths(lock, facts["groups"]),
                ar_site_packages=_ar_site_packages(), cache_dir=cache_root(self.environ),
                index_url=lock["index_url"], environ=self.environ, progress=progress, cancelled=cancelled,
                select=True, **({"replace": True} if replace else {}))
        except (EnvironmentUnavailable, python_environment.EnvironmentError_) as refusal:
            self._refused(refusal, facts)
            raise
        changed = receipt["environment"] != before
        done = {**facts, "environment": receipt["environment"][:16], "reused": receipt["reused"],
                "seconds": receipt["seconds"], "distributions": receipt.get("distributions"), "changed": changed}
        self._row("done", "The Python environment is built and selected", done, outcome="succeeded")
        if changed:
            self._after_change()
        return receipt

    def repair(self, folder: Path | None, problem: str, *, settle_mark: bool = True,
               cancelled: Callable[[], bool] | None = None, replace: bool = False) -> None:
        """A launch found the selection unusable: build(select=True) once, in the activation's turn (F7), for the
        selection's groups; for an unreadable record (F11), for the installed groups. Reported in AR's log. A repair
        that rebuilt the environment removes the server's attempt mark (S1b), except the follow's own check, which
        keeps the count (settle_mark=False) so a broken environment can't make AR alternate. cancelled (the follow's
        stop) is asked by the turn wait and the build (F18). replace (after a failed full check): the selected folder is
        built again even though its identity check passes."""
        lock_path = set_lock_path(self.environ)
        if lock_path is None:
            return
        with self._turn(cancelled):
            try:
                record = python_environment.selected(environments_root(self.environ))
            except (OSError, ValueError):
                record = None
            if isinstance(record, dict) and isinstance(record.get("groups"), list):
                if (
                    folder is not None
                    and isinstance(record.get("environment"), str)
                    and environments_root(self.environ) / record["environment"] != folder
                ):
                    return
                self._row("repair", "Repairing the selected Python environment once",
                          {"groups": record["groups"], "code": problem}, level="warning")
                self._run_locked(lock_path, {}, groups=[group for group in record["groups"]
                                                        if group != python_environment.CORE_GROUP], force=True,
                                 cancelled=cancelled, replace=replace)
                if settle_mark:
                    clear_server_attempt(self.environ)
                return
            self._row("repair", "Repairing the Python environment selection from the installed components",
                      {"code": "selection_unreadable"}, level="warning")
            if self.state is None:
                refusal = EnvironmentUnavailable("the installed components can't be read to repair the Python "
                                                 "environment", "no_state")
                self._refused(refusal, {})
                raise refusal
            self._run_locked(lock_path, self.state(), force=True, quiet=True, cancelled=cancelled)
            if settle_mark:
                clear_server_attempt(self.environ)

    def _after_change(self) -> None:
        """After a selection change the server needs a restart. In Full auto (its runtime stops run without asking) it
        asks for the existing in-place restart, which waits for idle. Otherwise, or when there is no restart to ask or
        asking fails (F10), AR's log says a restart is needed (restart_needed() is what a page notice reads)."""
        if not restart_needed(self.environ):
            return
        if self.restart is not None and full_auto_restarts(self.environ):
            try:
                self.restart()
            except Exception:
                pass
            else:
                self._row("restart", "Asked for AR's in-place restart to use the new Python environment", {})
                return
        self._row("restart", "AR needs a restart to use the new Python environment; until then it keeps the "
                  "packages it started with", {})


_CONFIGURED: dict[str, Any] = {"log": None, "restart": None, "state": None}


def configure(*, operation_log: Any = None, restart: Callable[[], Any] | None = None,
              state: Callable[[], Mapping[str, Any]] | None = None) -> None:
    """The server's log, its in-place restart and its installed state, for the activation and for repairs started by
    launch sites."""
    _CONFIGURED.update(log=operation_log, restart=restart, state=state)


def default_activation() -> Activation:
    return Activation(operation_log=_CONFIGURED["log"], restart=_CONFIGURED["restart"], state=_CONFIGURED["state"])


_REPAIRS: dict[str, threading.Thread] = {}
_FAILED_REPAIRS: dict[str, str] = {}  # F8: folder (or the unreadable selection) -> the failed repair's plain words.
_REPAIRS_LOCK = threading.Lock()
_UNREADABLE = "<selection>"


def background_repair(folder: Path | None, problem: str) -> None:
    """A launch site's repair: build(select=True) once for the selection's groups, in the background, so the launch holds
    no lock, lease or load phase while uv runs. This launch is refused meanwhile in plain words; a launch while that
    repair runs starts no other. After a failed repair (F8) later launches are refused with its words and start
    nothing, until an install's activation runs or AR restarts. The repair reports in AR's log."""
    key = str(folder) if folder is not None else _UNREADABLE
    with _REPAIRS_LOCK:
        failed = _FAILED_REPAIRS.get(key)
        if failed is not None:
            raise EnvironmentUnavailable(f"the selected Python environment can't be used; its repair failed ({failed}). "
                                         "Install a component again or restart AR", "repair_failed")
        running = _REPAIRS.get(key)
        if running is None or not running.is_alive():
            running = threading.Thread(target=_repair_reported, args=(key, folder, problem), daemon=True,
                                       name="ar-python-environment-repair")
            _REPAIRS[key] = running
            running.start()
    raise EnvironmentUnavailable("the selected Python environment can't be used and is being repaired; start this "
                                 "again once AR's log shows the repair finished", "repairing")


def _repair_reported(key: str, folder: Path | None, problem: str) -> None:
    try:
        default_repair(folder, problem)
        found = selected_environment()
        if found is None:
            raise EnvironmentUnavailable("nothing is selected after the repair", "unusable_after_repair")
        try:
            group_launch.check(found)
        except group_launch.Unusable as again:
            raise EnvironmentUnavailable(f"it can't be used after the repair: {again}", "unusable_after_repair") from None
    except (EnvironmentUnavailable, python_environment.EnvironmentError_) as refusal:
        failed = str(refusal)
        if getattr(refusal, "code", "") == "unusable_after_repair":
            default_activation()._refused(refusal, {})  # The activation wrote the rows of a refused build itself.
    except Exception as error:
        refusal = EnvironmentUnavailable(f"the Python environment repair failed ({type(error).__name__})",
                                         "repair_failed")
        failed = str(refusal)
        default_activation()._refused(refusal, {})
    else:
        return
    with _REPAIRS_LOCK:
        _FAILED_REPAIRS[key] = failed


def _as_started(executable: str) -> Path | None:
    """F20: the program a launch starts: a bare name found on AR's PATH, as the OS starts it (never against the working
    folder); None when PATH has no such program. A path is that path."""
    if os.sep in str(executable):
        return Path(executable)
    found = shutil.which(str(executable), path=os.environ.get("PATH", os.defpath))
    return Path(found) if found is not None else None


def image_interpreter(executable: str) -> bool:
    """F15: the image's own interpreter, judged resolved, the way image_console_script judges a console script. F20: a
    bare name is first found on PATH, as the OS starts it, never against the working folder."""
    try:
        found = _as_started(executable)
        return found is not None and found.resolve() == Path(IMAGE_PYTHON).resolve()
    except (OSError, RuntimeError):
        return False


class StartupFollow:
    """F13/F14 as a shutdown participant: once after AR serves, in the background, Activation.follow in its turn.
    stop() cancels it and waits for it to end (F18: the turn wait, uv, the compile, the full rehash and the removals all
    ask cancelled(), so the end comes within a second or two; there is no timer that gives up and leaves it running)."""

    participant_id = "python-environment-follow"

    def __init__(self, activation: Callable[[], Activation] | None = None) -> None:
        self._activation = activation or default_activation
        self._serving = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._check_server = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="ar-python-environment-follow", daemon=True)
        self._thread.start()

    def serving(self) -> None:
        """AR's listener serves now; the follow-up may begin. S1: the server's attempt mark is settled first (a few
        small file operations; the full check of S1b runs in this follow's thread, never in the start)."""
        try:
            self._check_server = server_serving(self._activation())
        except Exception:
            pass  # The mark never stops the server.
        self._serving.set()

    def _run(self) -> None:
        self._serving.wait()
        if self._check_server and not self._stopping.is_set():
            try:
                check_server(self._activation(), cancelled=self._stopping.is_set)
            except Exception:
                pass  # The check reports its own rows; it never stops the follow.
        elif not self._stopping.is_set():
            try:
                repair_after_serving(self._activation(), cancelled=self._stopping.is_set)
            except Exception:
                pass  # The repair reports its own rows; it never stops the follow.
        if not self._stopping.is_set():
            self._activation().follow(cancelled=self._stopping.is_set)

    def stop(self) -> dict:
        self._stopping.set()
        self._serving.set()
        if self._thread is not None:
            self._thread.join()
        return {"python_environment_follow_stopped": True}


def image_console_script(executable: str) -> bool:
    """The image's own console script (in this interpreter's scripts folder), not an isolated runtime's executable. A
    bare name is found on AR's PATH first, as for image_interpreter (F20)."""
    import sysconfig
    try:
        found = _as_started(executable)
        return found is not None and found.resolve().parent == Path(sysconfig.get_path("scripts")).resolve()
    except OSError:
        return False


def default_repair(folder: Path, problem: str) -> None:
    """A launch site's repair: build(select=True) once for the selection's groups, reported in AR's log."""
    default_activation().repair(folder, problem)


def full_auto_restarts(environ: Mapping[str, str] | None = None) -> bool:
    from .harness_settings import FULL_AUTO_NEVER_ASKS_ENV, FULL_AUTO_SKIP_STOPS_ENV
    environ = os.environ if environ is None else environ
    return (environ.get(FULL_AUTO_NEVER_ASKS_ENV) == "1"
            or "runtime_stops" in environ.get(FULL_AUTO_SKIP_STOPS_ENV, "").split())


def restart_needed(environ: Mapping[str, str] | None = None) -> bool:
    """True when the server could start through the wrapper and runs in another environment than the selected one."""
    environ = os.environ if environ is None else environ
    if environ.get(SERVER_START_ENV) != "1":
        return False
    try:
        folder = selected_environment(environ)
    except EnvironmentUnavailable:
        return False
    running = environ.get("AR_PYTHON_ENVIRONMENT")
    return (folder is not None and not _use_image_packages(folder, ("PIL",))
            and (running is None or Path(running).name != folder.name))


def server_attempt_path(environ: Mapping[str, str] | None = None) -> Path:
    return environments_root(environ) / SERVER_ATTEMPT


def _server_attempt(environ: Mapping[str, str] | None) -> dict | None:
    """The attempt mark, or None when there is none or it can't be read (then it is treated as none)."""
    try:
        with open(server_attempt_path(environ), "rb") as stream:
            mark = json.loads(stream.read(4096))
    except (OSError, ValueError):
        return None
    if (not isinstance(mark, dict) or not isinstance(mark.get("environment"), str)
            or not isinstance(mark.get("failures"), int) or mark["failures"] < 0):
        return None
    return {"environment": mark["environment"], "attempt": mark.get("attempt") is True,
            "failures": mark["failures"], "retry": mark.get("retry") is True,
            **({"new_image": True} if mark.get("new_image") is True else {})}  # S1c: set by a new image.


def _image(environ: Mapping[str, str] | None) -> str | None:
    """S1c: the Linux image this server runs on. start.sh exports AR_BUILD_ID before the server's start and refuses to
    start when it differs from /etc/agent-rocko-build-id, which setup.sh writes ("build-" + the rootfs sha256 of the
    installed export) when a distro is installed from an image and nothing else writes: a source update only reads it
    (update_application_source.py) and a restart keeps it. So it changes when, and only when, the image is replaced.
    None (no start.sh: tests and tools) leaves S1c out."""
    value = (os.environ if environ is None else environ).get("AR_BUILD_ID")
    return value if isinstance(value, str) and 0 < len(value) <= 256 else None


def _checked_image(environ: Mapping[str, str] | None) -> str | None:
    """S1c: the image the server last ran wrapped under, or the selected environment was last checked under."""
    try:
        with open(environments_root(environ) / SERVER_IMAGE, "rb") as stream:
            record = json.loads(stream.read(4096))
    except (OSError, ValueError):
        return None
    return record.get("image") if isinstance(record, dict) and isinstance(record.get("image"), str) else None


def _note_image(environ: Mapping[str, str] | None) -> None:
    """S1c: this image carried the server wrapped, or the environment was checked under it. Never stops the server."""
    image = _image(environ)
    if image is None or _checked_image(environ) == image:
        return
    try:
        root = environments_root(environ)
        root.mkdir(parents=True, exist_ok=True)
        temporary = root / f"{SERVER_IMAGE}.{os.getpid()}"
        temporary.write_bytes(json.dumps({"image": image}, sort_keys=True).encode("utf-8"))
        with open(temporary, "rb") as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, root / SERVER_IMAGE)
    except OSError:
        pass  # Not noted: the next start under this image checks once more.


def clear_server_attempt(environ: Mapping[str, str] | None = None) -> None:
    server_attempt_path(environ).unlink(missing_ok=True)


def _write_server_attempt(environ: Mapping[str, str] | None, mark: Mapping[str, Any]) -> None:
    path = server_attempt_path(environ)
    temporary = path.with_name(f"{SERVER_ATTEMPT}.{os.getpid()}")
    temporary.write_bytes(json.dumps(dict(mark), sort_keys=True).encode("utf-8"))
    with open(temporary, "rb") as stream:
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _selected_name(environ: Mapping[str, str] | None) -> str | None:
    try:
        folder = selected_environment(environ)
    except EnvironmentUnavailable:
        return None
    return folder.name if folder is not None else None


def environ_running(environ: Mapping[str, str] | None) -> bool:
    """The server runs through the wrapper (the wrapper sets AR_PYTHON_ENVIRONMENT)."""
    return (os.environ if environ is None else environ).get("AR_PYTHON_ENVIRONMENT") is not None


def server_serving(activation: Activation) -> bool:
    """S1/S1b, at the point AR serves (small file operations only). A server running wrapped removes the mark: the
    count starts again. A server running unwrapped while the mark names the selected environment: after the first
    wrapped start that did not serve, True (the follow checks the environment in full, once); when AR stays unwrapped
    for it (S1b rule 4), one row saying so at each start. S1c: a server running wrapped, or one with nothing selected,
    notes the image (nothing is left to check under it); a start the new image made unwrapped says so in one row."""
    environ = activation.environ
    try:
        nothing_selected = selected_environment(environ) is None
    except EnvironmentUnavailable:
        nothing_selected = False
    if environ_running(environ) or nothing_selected:
        _note_image(environ)
    mark = _server_attempt(environ)
    if mark is None:
        return False
    if mark.get("new_image") and mark["failures"] == 1 and not mark["retry"] and not environ_running(environ):
        activation._row("server", SENTENCES["server_new_image"],
                        {"code": "server_new_image", "environment": mark["environment"][:16]}, level="info")
    running = environ.get("AR_PYTHON_ENVIRONMENT")
    if running is not None:
        if Path(running).name == mark["environment"]:
            clear_server_attempt(environ)
        return False
    if _selected_name(environ) != mark["environment"] or mark["attempt"]:
        return False
    if mark["failures"] >= 2:
        activation._row("server", SENTENCES["server_not_carried"],
                        {"code": "server_not_carried", "environment": mark["environment"][:16],
                         "failures": mark["failures"]}, level="warning")
        return False
    return mark["failures"] == 1 and not mark["retry"]


def check_server(activation: Activation, cancelled: Callable[[], bool] | None = None) -> None:
    """S1b rule 2, in the follow's thread after AR serves: the environment that did not carry the server is checked
    in full once (its identity, then every RECORD file's hash; cancellable per file, F18), repaired once if the check
    finds a fault, and one row says what was found. Passed or repaired: the next start tries it wrapped again (rule 3).
    A failed repair: AR stays unwrapped for it (rule 4). A cancelled check changes nothing; the next unwrapped start
    checks again."""
    environ = activation.environ
    mark = _server_attempt(environ)
    name = _selected_name(environ)
    if mark is None or name != mark["environment"] or mark["attempt"] or mark["failures"] != 1 or mark["retry"]:
        return
    folder = environments_root(environ) / name
    try:
        group_launch.check(str(folder))
        problems = len(python_environment.full_check(folder, cancelled=cancelled)["problems"])
    except python_environment.EnvironmentError_:
        return  # Cancelled (AR is stopping).
    except (group_launch.Unusable, OSError, ValueError, KeyError, TypeError):
        problems = -1  # Not checkable as it is: repaired.
    found = "in_order"
    if problems:
        try:
            # Its files failed the full check: built again even though the cheap identity check may pass.
            activation.repair(folder, "unusable", settle_mark=False, cancelled=cancelled, replace=True)
            group_launch.check(str(folder))  # Retry only once the rebuilt one passes.
            found = "repaired"
        except Exception:
            if cancelled is not None and cancelled():
                return  # A cancelled repair changes nothing, as a cancelled check; the next unwrapped start checks.
            found = "repair_failed"
    mark = _server_attempt(environ)
    code = "server_image_checked" if mark is not None and mark.get("new_image") else "server_checked"
    if mark is not None and mark["environment"] == name:
        mark.pop("new_image", None)
        if found == "repair_failed":
            mark.update(failures=2, retry=False)
        else:
            mark.update(retry=True)
        _write_server_attempt(environ, mark)
        if _selected_name(environ) == name:  # S1c: only the selection that was checked (a failed repair: S1b rule 4).
            _note_image(environ)
    activation._row("server", SENTENCES[code],
                    {"code": code, "environment": name[:16], "found": found,
                     "problems": max(problems, 0)}, level="warning" if found != "in_order" else "info")


def repair_after_serving(activation: Activation, cancelled: Callable[[], bool] | None = None) -> None:
    """Baby step 8, step 5: the server's start never builds (main gives server_environment no repair), so a selected
    environment that fails its identity check is repaired here, once, in the follow's thread after AR serves; then
    _after_change, which says a restart is needed or, in Full auto, asks for the in-place restart (a repair keeps the
    environment's name, so the build itself sees no selection change). A refused or cancelled repair has written its
    own rows. An unreadable record is the follow's own run (F11). Launch sites keep their own repair."""
    environ = activation.environ
    try:
        folder = selected_environment(environ)
    except EnvironmentUnavailable:
        return
    if folder is None:
        return
    try:
        group_launch.check(folder)
        return
    except group_launch.Unusable:
        pass
    try:
        activation.repair(folder, "unusable", cancelled=cancelled)
    except (EnvironmentUnavailable, python_environment.EnvironmentError_):
        return
    try:  # No restart without a repair that worked: one row, and the server keeps running unwrapped.
        found = selected_environment(environ)
        if found is None:
            raise group_launch.Unusable("nothing is selected")
        group_launch.check(found)
    except (group_launch.Unusable, EnvironmentUnavailable) as again:
        activation._refused(EnvironmentUnavailable(f"it can't be used after the repair: {again}",
                                                   "unusable_after_repair"), {})
        return
    activation._after_change()


def server_environment(environ: Mapping[str, str] | None = None,
                       repair: Callable[[Path, str], None] | None = None) -> Path | None:
    """For the server's start: the selected environment when it is usable, after at most one repair; None (start as
    today, from the image's site-packages) when nothing is selected or it stays unusable. Never loops.
    S1/S1b: a wrapped start that did not serve is counted here, at the next start. After one, the start is unwrapped
    until the follow's check allows one more try; after two in a row, it stays unwrapped for that environment until a
    new selection or a repair that rebuilt it. A wrapped start writes its attempt first."""
    selected = _selected_name(environ)
    mark = _server_attempt(environ)
    if mark is not None and mark["environment"] != selected:
        mark = None  # A new selection (or none): the count starts again.
        clear_server_attempt(environ)
    if mark is not None and mark["attempt"]:  # The last wrapped start did not serve.
        mark.update(attempt=False, failures=mark["failures"] + 1, retry=False)
        _write_server_attempt(environ, mark)
    image = _image(environ)
    if (selected is not None and image is not None and _checked_image(environ) != image
            and (mark is None or mark["failures"] < 2)):
        # S1c: an environment carries the server under a new Linux image only after it was checked under that image.
        # As S1b's one failure with no retry: this start is unwrapped, the follow checks it, the next start is wrapped.
        try:
            _write_server_attempt(environ, {"environment": selected, "attempt": False, "failures": 1, "retry": False,
                                            "new_image": True})
        except OSError:
            pass  # Unwrapped all the same; the next start under this image tries again.
        print("AR starts without its selected Python environment: the Linux image is new; the environment is checked "
              "under it first", file=sys.stderr)
        return None
    if mark is not None and mark["failures"] and not (mark["failures"] == 1 and mark["retry"]):
        print("AR starts without its selected Python environment: the last start through it did not serve",
              file=sys.stderr)
        return None
    try:
        argv = launch_argv([IMAGE_PYTHON], environ=environ, repair=repair, required_packages=("PIL",))
        folder = Path(argv[4]) if len(argv) > 1 else None
    except (EnvironmentUnavailable, python_environment.EnvironmentError_) as refusal:
        print(f"AR starts without its selected Python environment: {refusal}", file=sys.stderr)
        folder = None
    if folder is None:
        return None
    mark = _server_attempt(environ)  # A repair just now that rebuilt it removed the mark.
    failures = mark["failures"] if mark is not None and mark["environment"] == folder.name else 0
    try:
        _write_server_attempt(environ, {"environment": folder.name, "attempt": True, "failures": failures,
                                        "retry": False})
    except OSError as error:
        print(f"AR starts without its selected Python environment: its start mark can't be written "
              f"({type(error).__name__})", file=sys.stderr)
        return None
    return folder


def main(argv: Sequence[str]) -> int:
    """python -I -B -m agent_rocko.python_environment_use server-environment: prints the folder the server should start
    in through the wrapper, or nothing. For start.sh, which an image build bakes in. Baby step 8, step 5: the start
    never builds; an unusable environment starts the server unwrapped and the follow repairs it after AR serves
    (repair_after_serving), so the guardian's wait for health never holds a build."""
    if list(argv) != ["server-environment"]:
        print("usage: python -m agent_rocko.python_environment_use server-environment", file=sys.stderr)
        return 2
    folder = server_environment()
    if folder is not None:
        print(folder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
