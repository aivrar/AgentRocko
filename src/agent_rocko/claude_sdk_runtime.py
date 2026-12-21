"""Persistent SDK releases inside AR state, with nonblocking execution leases.

The SDK owns its bundled CLI version. A release is installed at its final path
before publication, so venv interpreter paths never depend on a staging rename.
"""
from contextlib import contextmanager
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import uuid

from packaging.version import Version

from .bounded_json import read_bounded_json
from .native_cli_runtime import MAX_DOCUMENT, write_document

COMPONENT = "cli.claude"
SOURCE_URL = "https://pypi.org/pypi/claude-agent-sdk/json"
CODEX_COMPONENT = "cli.codex"
CODEX_SOURCE = "https://pypi.org/pypi/openai-codex/json"
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){2}")
RELEASE = re.compile(r"release-[0-9a-f]{32}")


def stable_sdk_version(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9][0-9A-Za-z.!_-]{0,63}", value):
        raise ValueError("Invalid SDK version")
    version = Version(value)
    if version.is_prerelease or version.local is not None:
        raise ValueError("A stable SDK release is required")
    return value


def latest_compatible_version(document):
    from packaging.specifiers import SpecifierSet
    from packaging.tags import sys_tags
    from packaging.utils import InvalidWheelFilename, parse_wheel_filename
    import platform
    tags = set(sys_tags())
    for value in sorted(document["releases"], key=Version, reverse=True):
        version = Version(value)
        if version.is_prerelease or version.local is not None:
            continue
        for file in document["releases"][value]:
            if file["packagetype"] != "bdist_wheel" or file.get("yanked") or platform.python_version() not in SpecifierSet(file.get("requires_python") or ""):
                continue
            try:
                _, wheel_version, _, supported = parse_wheel_filename(file["filename"])
            except InvalidWheelFilename:
                continue
            if wheel_version == version and tags & supported:
                return stable_sdk_version(value)
    raise ValueError("No compatible stable SDK wheel on PyPI")


class ClaudeSdkRuntimeStore:
    component = COMPONENT
    package = "claude-agent-sdk"
    source_url = SOURCE_URL
    folder = COMPONENT
    cli_suffix = "/claude_agent_sdk/_bundled/claude"

    def __init__(self, state_root):
        self.state_root = Path(state_root).absolute()
        self.root = self.state_root / "component-updates" / "runtimes" / self.folder

    def directory(self, component=None, *, create=True):
        if component not in (None, self.component):
            raise ValueError("unsupported SDK component")
        for path in (self.root.parent.parent, self.root.parent, self.root):
            if path.is_symlink():
                raise ValueError("SDK runtime directory cannot be a link")
        if create:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self.root

    @contextmanager
    def lock(self, component=None, *, writer=False, update=False):
        import fcntl
        path = self.directory(component) / ("update.lock" if update else "execution.lock")
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(descriptor, (fcntl.LOCK_EX if writer else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            yield
        finally:
            os.close(descriptor)

    def record(self, component=None):
        path = self.directory(component, create=False) / "active.json"
        if path.is_symlink():
            raise ValueError("SDK release record cannot be a link")
        if not path.exists():
            return None
        value = read_bounded_json(path, max_bytes=MAX_DOCUMENT)
        if (not isinstance(value, dict) or set(value) != {"schema_version", "current", "previous"}
                or type(value["schema_version"]) is not int or value["schema_version"] != 1):
            raise ValueError("invalid SDK release record")
        self.paths(value["current"])
        if value["previous"] is not None:
            # Rollback qualifies the retained files when they are selected.
            self.paths(value["previous"], require_files=False)
        return value

    def paths(self, entry, *, require_files=True):
        if (not isinstance(entry, dict) or set(entry) - {"installed_at_ns"} != {
                "directory", "sdk_version", "cli_version", "cli_path", "cli_bytes", "cli_sha256"}
                or ("installed_at_ns" in entry and (type(entry["installed_at_ns"]) is not int or entry["installed_at_ns"] <= 0))
                or not isinstance(entry["directory"], str) or not RELEASE.fullmatch(entry["directory"])
                or not isinstance(entry["cli_version"], str) or not VERSION.fullmatch(entry["cli_version"])
                or type(entry["cli_bytes"]) is not int or not 0 < entry["cli_bytes"] <= 512 * 1024**2
                or not isinstance(entry["cli_sha256"], str)
                or re.fullmatch(r"[0-9a-f]{64}", entry["cli_sha256"]) is None):
            raise ValueError("invalid SDK release identity")
        stable_sdk_version(entry["sdk_version"])
        name = entry["cli_path"]
        if not isinstance(name, str) or len(name) > 512:
            raise ValueError("invalid SDK executable path")
        relative = PurePosixPath(name)
        if (str(relative) != name or relative.is_absolute() or ".." in relative.parts
                or "\\" in name or not name.endswith(self.cli_suffix)):
            raise ValueError("invalid SDK executable path")
        tree = self.directory() / entry["directory"]
        cli = tree.joinpath(*relative.parts)
        for path in (tree, *cli.relative_to(tree).parents):
            candidate = path if path.is_absolute() else tree / path
            if candidate.is_symlink():
                raise ValueError("SDK release cannot follow a directory link")
        python = tree / "bin/python"
        # venv's interpreter links to AR's fixed Linux Python; it is not a
        # Windows executable and is never selected through ambient PATH.
        if (cli.is_symlink() or (tree / "bin").is_symlink()
                or (require_files and (not tree.is_dir() or not cli.is_file()
                                       or cli.stat().st_size != entry["cli_bytes"] or not python.is_file()))):
            raise ValueError("SDK release files are unavailable")
        return python, cli

    @contextmanager
    def execution(self):
        with self.lock():
            record = self.record()
            if record is None:
                raise ValueError(f"{self.package} is not installed; install it from Runtime updates")
            yield self.paths(record["current"])

    def clean(self, keep):
        """Only under the exclusive execution lock; never remove active releases. Renames; prune deletes."""
        for path in self.directory().iterdir():
            if RELEASE.fullmatch(path.name) and path.name not in keep:
                if path.is_symlink() or not path.is_dir() or path.parent != self.root:
                    raise ValueError("unsafe SDK cleanup target")
                os.replace(path, self.root / ("retired-" + uuid.uuid4().hex))

    def prune(self):
        """Remove unreferenced releases only while no call holds the execution lock.

        Called under the update lock. Best effort, as in NativeCliRuntimeStore.prune:
        folders are renamed under the lock and deleted after it.
        """
        try:
            with self.lock(writer=True):
                saved = self.record()
                self.clean({entry["directory"] for key, entry in (saved or {}).items()
                            if key in {"current", "previous"} and entry is not None})
            for path in self.directory().glob("retired-*"):
                if re.fullmatch(r"retired-[0-9a-f]{32}", path.name) and path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
            return True
        except (OSError, ValueError):
            return False

    def discard_unpublished(self, tree):
        """Discard this updater's candidate under its update lock only.

        Execution leases can only resolve published releases. Re-read durable
        truth because activation may publish before a later fsync failure.
        Whole-inventory cleanup still requires the execution writer lock.
        """
        if (tree.parent != self.directory() or not RELEASE.fullmatch(tree.name)
                or tree.is_symlink() or (tree.exists() and not tree.is_dir())):
            raise ValueError("unsafe SDK staging cleanup target")
        saved = self.record()
        if any(entry is not None and entry["directory"] == tree.name
               for key, entry in (saved or {}).items() if key in {"current", "previous"}):
            return
        if tree.exists():
            shutil.rmtree(tree)

    def activate(self, entry):
        self.paths(entry)
        previous = self.record()
        write_document(self.directory() / "active.json", {
            "schema_version": 1, "current": entry,
            "previous": None if previous is None else previous["current"],
        })


class CodexSdkRuntimeStore(ClaudeSdkRuntimeStore):
    component = CODEX_COMPONENT
    package = "openai-codex"
    source_url = CODEX_SOURCE
    # The old CLI record remains available until the first SDK is published.
    folder = "cli.codex-sdk"
    cli_suffix = "/codex"  # The SDK resolves the binary from its own verified runtime wheel.

    @staticmethod
    def note_served(python):
        try:
            marker = Path(python).parent.parent / "served"
            if not marker.exists():
                marker.touch(mode=0o600)
        except OSError:
            pass  # Keep offering the CLI if this optional receipt cannot be saved.

    def cli_rollback(self, record):
        from .native_cli_runtime import NativeCliRuntimeStore
        if record is None or (record["previous"] and any(
                (self.root / record[key]["directory"] / "served").is_file() for key in ("current", "previous"))):
            return None
        old = NativeCliRuntimeStore(self.state_root)
        legacy = old.record(self.component)
        if legacy:
            current = legacy["current"]
            binary = old.directory(self.component, create=False) / current["directory"] / current["lock"]["probe"]["executable"]
        else:
            components = Path(os.environ.get("AR_COMPONENT_ROOT") or self.state_root / "components/runtime")
            binary = components / "components/cli.codex/bin/codex"
        return "retained Codex CLI" if binary.is_file() and not binary.is_symlink() and os.access(binary, os.X_OK) else None
