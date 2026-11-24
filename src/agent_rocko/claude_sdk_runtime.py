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

from .bounded_json import read_bounded_json
from .native_cli_runtime import MAX_DOCUMENT, write_document

COMPONENT = "cli.claude"
SOURCE_URL = "https://pypi.org/pypi/claude-agent-sdk/json"
MINIMUM_VERSION = "0.2.160"
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){2}")
RELEASE = re.compile(r"release-[0-9a-f]{32}")


class ClaudeSdkRuntimeStore:
    def __init__(self, state_root):
        self.root = Path(state_root).absolute() / "component-updates" / "runtimes" / COMPONENT

    def directory(self, component=COMPONENT):
        if component != COMPONENT:
            raise ValueError("unsupported SDK component")
        for path in (self.root.parent.parent, self.root.parent, self.root):
            if path.is_symlink():
                raise ValueError("SDK runtime directory cannot be a link")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self.root

    @contextmanager
    def lock(self, component=COMPONENT, *, writer=False, update=False):
        import fcntl
        path = self.directory(component) / ("update.lock" if update else "execution.lock")
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(descriptor, (fcntl.LOCK_EX if writer else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            yield
        finally:
            os.close(descriptor)

    def record(self):
        path = self.directory() / "active.json"
        if not path.exists():
            return None
        if path.is_symlink():
            raise ValueError("SDK release record cannot be a link")
        value = read_bounded_json(path, max_bytes=MAX_DOCUMENT)
        if (not isinstance(value, dict) or set(value) != {"schema_version", "current", "previous"}
                or type(value["schema_version"]) is not int or value["schema_version"] != 1):
            raise ValueError("invalid SDK release record")
        for index, entry in enumerate((value["current"], value["previous"])):
            if index == 1 and entry is None:
                continue
            self.paths(entry)
        return value

    def paths(self, entry):
        if (not isinstance(entry, dict) or set(entry) != {
                "directory", "sdk_version", "cli_version", "cli_path", "cli_bytes", "cli_sha256"}
                or not isinstance(entry["directory"], str) or not RELEASE.fullmatch(entry["directory"])
                or any(not isinstance(entry[key], str) or not VERSION.fullmatch(entry[key])
                       for key in ("sdk_version", "cli_version"))
                or type(entry["cli_bytes"]) is not int or not 0 < entry["cli_bytes"] <= 512 * 1024**2
                or not isinstance(entry["cli_sha256"], str)
                or re.fullmatch(r"[0-9a-f]{64}", entry["cli_sha256"]) is None):
            raise ValueError("invalid SDK release identity")
        name = entry["cli_path"]
        if not isinstance(name, str) or len(name) > 512:
            raise ValueError("invalid SDK executable path")
        relative = PurePosixPath(name)
        if (str(relative) != name or relative.is_absolute() or ".." in relative.parts
                or "\\" in name or not name.endswith("/claude_agent_sdk/_bundled/claude")):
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
        if (not tree.is_dir() or cli.is_symlink() or not cli.is_file()
                or cli.stat().st_size != entry["cli_bytes"] or not python.is_file()
                or (tree / "bin").is_symlink()):
            raise ValueError("SDK release files are unavailable")
        return python, cli

    @contextmanager
    def execution(self):
        with self.lock():
            record = self.record()
            if record is None:
                raise ValueError("Claude SDK is not installed; install it from Runtime updates")
            yield self.paths(record["current"])

    def clean(self, keep):
        """Only under the exclusive execution lock; never remove active releases. Renames; prune deletes."""
        from itertools import islice
        entries = list(islice(self.directory().iterdir(), 33))
        if len(entries) > 32:
            raise ValueError("SDK release inventory exceeds its bound")
        for path in entries:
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
                if path.is_dir() and not path.is_symlink():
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
