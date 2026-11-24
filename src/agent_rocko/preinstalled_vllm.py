"""Register an exact, already-installed vLLM wheel; never install packages.

This is an explicit maintenance/test operation, not an immutable-rootfs install.
Startup reconciliation restores the active build's selected components; if that
build did not select vLLM, it clears this registration. Durable delivery must use
the component lifecycle rather than modifying its frozen selection or receipts.
"""

from __future__ import annotations

import ast
import base64
import csv
import hashlib
import io
import json
import os
import stat
import sys
import sysconfig
import zipfile
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any
from agent_rocko.group_launch import base_interpreter

from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.shared_dependency_graph import SharedPythonGraph

COMPONENT = "inference.vllm"
GROUPS = ("python.accelerated-inference", "python.vllm-runtime")


class PreinstalledVllmError(RuntimeError):
    """The installed files cannot be registered as the qualified target."""


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=True).encode()).hexdigest()


def _real_path(path: Path) -> None:
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise PreinstalledVllmError("installed files must not traverse links")


def _file_hash(path: Path, expected_size: int | None = None) -> tuple[int, str]:
    _real_path(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 <= before.st_size <= 2 * 1024**3:
        raise PreinstalledVllmError(f"installed file is missing or unbounded: {path.name}")
    if expected_size is not None and before.st_size != expected_size:
        raise PreinstalledVllmError(f"installed file size differs: {path.name}")
    digest = hashlib.sha256()
    read_bytes = 0
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise PreinstalledVllmError("installed file changed while opening")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            read_bytes += len(chunk)
            if read_bytes > before.st_size:
                raise PreinstalledVllmError("installed file grew during verification")
            digest.update(chunk)
        after = os.fstat(stream.fileno())
    _real_path(path)
    def identity(value: os.stat_result) -> tuple[int, ...]:
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)

    # Windows path stat and descriptor stat use different ctime semantics.
    if (identity(before) != identity(after) or identity(path.stat()) != identity(after)
            or opened.st_ctime_ns != after.st_ctime_ns):
        raise PreinstalledVllmError("installed file changed during verification")
    return before.st_size, digest.hexdigest()


def verify_installed_wheel(wheel_path: Path, installed_root: Path) -> dict[str, Any]:
    """Compare every payload file to RECORD in an independently verified wheel."""
    _real_path(installed_root)
    with zipfile.ZipFile(wheel_path) as wheel:
        files = [row for row in wheel.infolist() if not row.is_dir()]
        names = {row.filename for row in files}
        records = [row for row in files if row.filename.endswith(".dist-info/RECORD")]
        if (len(files) != len(names) or not 1 <= len(files) <= 20000
                or len(records) != 1 or records[0].file_size > 4 * 1024**2):
            raise PreinstalledVllmError("wheel file manifest is invalid or unbounded")
        rows = list(csv.reader(io.StringIO(wheel.read(records[0]).decode("utf-8"))))
    seen: set[str] = set()
    proof: list[tuple[str, int, str]] = []
    total = 0
    for row in rows:
        if len(row) != 3:
            raise PreinstalledVllmError("wheel RECORD row is invalid")
        name, encoded, length = row
        relative = PurePosixPath(name)
        if (name in seen or name not in names or relative.is_absolute()
                or ".." in relative.parts or "\\" in name
                or not relative.parts or ":" in name
                or relative.parts[0].endswith(".data")):
            raise PreinstalledVllmError("wheel RECORD path is invalid or unsupported")
        seen.add(name)
        if name == records[0].filename and not encoded and not length:
            continue  # pip rewrites RECORD; it does not describe executable payload.
        if not encoded.startswith("sha256=") or not length.isdecimal():
            raise PreinstalledVllmError("wheel RECORD requires exact SHA-256 and size")
        try:
            expected = base64.b64decode(encoded[7:] + "=" * (-len(encoded[7:]) % 4),
                                       altchars=b"-_", validate=True)
        except ValueError as error:
            raise PreinstalledVllmError("wheel RECORD hash is invalid") from error
        if len(expected) != 32:
            raise PreinstalledVllmError("wheel RECORD hash must be SHA-256")
        total += int(length)
        if total > 4 * 1024**3:
            raise PreinstalledVllmError("wheel installed payload exceeds its bound")
        size, actual = _file_hash(installed_root.joinpath(*relative.parts), int(length))
        if actual != expected.hex():
            raise PreinstalledVllmError(f"installed file hash differs: {name}")
        proof.append((name, size, actual))
    if seen != names:
        raise PreinstalledVllmError("wheel RECORD does not cover every payload file")
    return {"files": len(proof), "bytes": total,
            "files_sha256": _digest(sorted(proof)), "root": str(installed_root)}


def _verify_console_wrapper(executable: Path) -> None:
    """Accept the direct interpreter and the qualified pip-generated wrapper only."""
    try:
        if executable.stat().st_size > 64 * 1024:
            raise ValueError("unbounded console script")
        text = executable.read_text(encoding="utf-8")
        shebang = text.splitlines()[0]
        if not shebang.startswith("#!") or Path(shebang[2:]).resolve() != Path(base_interpreter()).resolve():
            raise ValueError("console script uses another interpreter")
        observed = ast.dump(ast.parse(text), include_attributes=False)
        for normalize in ("", "    sys.argv[0] = sys.argv[0].removesuffix('.exe')\n"):
            expected = ("import sys\nfrom vllm.entrypoints.cli.main import main\n"
                        "if __name__ == '__main__':\n" + normalize + "    sys.exit(main())\n")
            if observed == ast.dump(ast.parse(expected), include_attributes=False):
                return
        raise ValueError("console script does not match the qualified entrypoint")
    except (OSError, UnicodeError, ValueError, IndexError, SyntaxError) as error:
        raise PreinstalledVllmError("vLLM console wrapper failed verification") from error


def review_preinstalled_vllm(authority: OptionalComponentStateAuthority) -> dict[str, Any]:
    """Read-only proof bound to the current catalog, state and installed bytes."""
    if os.name != "posix":
        raise PreinstalledVllmError("run this check inside AR's Linux distro")
    state = authority.observe()
    component = next(row for row in authority.catalog["components"] if row["id"] == COMPONENT)
    if state["catalog_changed"] or component["target"]["qualification_status"] != "qualified":
        raise PreinstalledVllmError("component catalog must be current and qualified")
    if tuple(component["shared_dependency_groups"]) != GROUPS:
        raise PreinstalledVllmError("vLLM dependency groups differ from the supported graph")
    for group in authority.catalog["shared_dependency_groups"]:
        if group["id"] not in GROUPS:
            continue
        installed = state["shared_dependency_groups"].get(group["id"], {})
        if (installed.get("status") != "installed"
                or installed.get("installed_version") != group["target"]["version"]
                or installed.get("installed_ref") != group["target"]["ref"]):
            raise PreinstalledVllmError("qualified dependency group must already be installed")
    graph = SharedPythonGraph()
    observed = graph.observe(GROUPS)
    if not observed["environment_ready"]:
        raise PreinstalledVllmError("direct shared Python environment does not match its lock")
    distribution = metadata.distribution("vllm")
    root = Path(sysconfig.get_path("purelib"))
    if (distribution.version != component["target"]["version"]
            or Path(distribution.locate_file("")) != root):
        raise PreinstalledVllmError("vLLM must match the target in direct Python's package folder")
    entries = [entry for entry in distribution.entry_points
               if entry.group == "console_scripts" and entry.name == "vllm"]
    if len(entries) != 1 or entries[0].value != "vllm.entrypoints.cli.main:main":
        raise PreinstalledVllmError("vLLM console entrypoint differs")
    wheels = graph.verified_wheel_paths(graph.plan(("python.vllm-runtime",)))
    files = verify_installed_wheel(wheels["vllm"], root)
    executable = Path(sysconfig.get_path("scripts")) / "vllm"
    size, executable_hash = _file_hash(executable)
    if not size or not os.access(executable, os.X_OK):
        raise PreinstalledVllmError("vLLM entrypoint must be executable")
    _verify_console_wrapper(executable)
    plugins = sorted(({"name": entry.name, "value": entry.value,
                       "distribution": entry.dist.metadata.get("Name", ""),
                       "version": entry.dist.version}
                      for entry in metadata.entry_points(group="vllm.general_plugins")),
                     key=lambda entry: (entry["distribution"], entry["name"], entry["value"]))
    if len(plugins) > 256:
        raise PreinstalledVllmError("vLLM plugin inventory exceeds its bound")
    review = {"schema_version": 1, "component_id": COMPONENT,
              "revision": state["revision"], "catalog_fingerprint": authority.catalog_fingerprint,
              "target": dict(component["target"]), "shared_dependency_groups": list(GROUPS),
              "python_graph_digest": observed["plan_digest"], "installed_files": files,
              "entrypoint": {"path": str(executable), "bytes": size, "sha256": executable_hash},
              "installed_general_plugins": plugins, "inference_plugin_allowlist": [],
              "package_installation": False, "product_build": False}
    review["review_sha256"] = _digest(review)
    return review


def register_preinstalled_vllm(authority: OptionalComponentStateAuthority,
                              reviewed_sha256: str) -> dict[str, Any]:
    """Reverify the reviewed files before the normal CAS state transaction."""
    review = review_preinstalled_vllm(authority)
    if reviewed_sha256 != review["review_sha256"]:
        raise PreinstalledVllmError("review changed; inspect a fresh review before confirming")
    state = authority.apply_install_transaction(
        expected_revision=review["revision"],
        operation_id="preinstalled-vllm-" + reviewed_sha256,
        component_updates={COMPONENT: {"installed_version": review["target"]["version"],
                                      "installed_ref": review["target"]["ref"],
                                      "shared_dependency_groups": list(GROUPS)}},
        dependency_group_updates={})
    return {"review": review, "revision": state["revision"],
            "component": state["components"][COMPONENT]}
