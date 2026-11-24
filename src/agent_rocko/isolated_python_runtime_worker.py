"""Contained, offline assembly of one qualified inference Python runtime."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_rocko.bounded_json import read_bounded_json
from agent_rocko.component_packs import (
    MAX_COMPONENT_PACK_LOCK_BYTES, component_pack_lock_sha256, validate_component_pack_lock,
)
from agent_rocko.isolated_python_runtime import (
    MAX_MANIFEST_BYTES, _digest_file, assembly_disk_allowance, extract_owned_archive, tree_manifest,
)


def expansion_preflight(target: Path, spec: dict) -> dict:
    """Check the combined locked closure before creating any expanded files."""
    total_bytes = total_files = 0
    def reserve(size):
        nonlocal total_bytes, total_files
        total_files += 1
        total_bytes += size
        if total_bytes > spec["max_expanded_bytes"] or total_files > spec["max_expanded_files"]:
            raise RuntimeError("combined runtime expansion exceeds reviewed bounds")
    for field in ("interpreter_archive", "support_archive", "installer_archive"):
        if spec.get(field) is not None:
            with tarfile.open(target / spec[field], "r:*") as archive:
                for entry in archive:
                    reserve(entry.size)
    for wheel in (target / spec["wheel_directory"]).glob("*.whl"):
        with zipfile.ZipFile(wheel) as archive:
            for entry in archive.infolist():
                reserve(entry.file_size)
    return {"input_expanded_bytes": total_bytes, "input_expanded_entries": total_files,
            "assembly_disk_allowance": assembly_disk_allowance(spec)}


def portable_entrypoints(python: Path, entries: list[dict]) -> None:
    """Regenerate installed console wrappers without any absolute prefix."""
    seen = set()
    for entry in entries:
        name = entry["name"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name) or name in seen:
            raise RuntimeError("runtime console entrypoint names conflict or are unsafe")
        seen.add(name)
        target = python.parent / name
        if target.is_symlink():
            raise RuntimeError("runtime console entrypoint is a symlink")
        header = ("#!/bin/sh\n'''exec' \"$(CDPATH= cd -- \"$(/usr/bin/dirname -- \"$0\")\" && pwd)/"
                  + python.name + "\" -I -B \"$0\" \"$@\"\n' '''\n")
        body = ("if __name__ == '__main__':\n"
                "    import sys\n    from importlib.metadata import distribution\n"
                f"    entry = next(e for e in distribution({entry['package']!r}).entry_points "
                f"if e.group == {entry['group']!r} and e.name == {name!r})\n"
                "    sys.exit(entry.load()())\n")
        target.write_text(header + body, encoding="utf-8")
        target.chmod(0o755)


def validate_assembled_environment(observed: dict, lock: dict, root: Path) -> None:
    if observed["python"] != lock["python"]["version"]:
        raise RuntimeError("assembled Python version differs from qualified inputs")
    if (Path(observed["prefix"]).resolve() != (root / "python").resolve()
            or observed["prefix"] != observed["base_prefix"]):
        raise RuntimeError("assembled Python prefix differs from its owned runtime")
    expected, actual = lock["isolated_runtime"]["packages"], observed["packages"]
    if actual != expected:
        names = sorted(set(expected) | set(actual))
        changed = [name for name in names if expected.get(name) != actual.get(name)]
        details = [{"package": name[:128], "expected": str(expected.get(name))[:96],
                    "observed": str(actual.get(name))[:96]} for name in changed[:8]]
        raise RuntimeError("assembled package closure differs from qualified inputs: "
                           + json.dumps({"difference_count": len(changed), "differences": details}))


def assemble(request_path: Path) -> None:
    lock = validate_component_pack_lock(read_bounded_json(request_path, max_bytes=MAX_COMPONENT_PACK_LOCK_BYTES))
    spec = lock["isolated_runtime"]
    target = request_path.parent.resolve(strict=True)
    root = target / "runtime"
    if root.exists() or root.is_symlink():
        raise RuntimeError("runtime assembly target already exists")
    if shutil.disk_usage(target).free < assembly_disk_allowance(spec):
        raise RuntimeError("not enough disk headroom for reviewed runtime assembly")
    # Recheck the exact immutable inputs at the process boundary. No URL,
    # dependency resolver, unpinned wheel or ambient cache is used by assembly.
    for item in lock["files"]:
        path = target.joinpath(*item["relative_path"].split("/"))
        if (path.is_symlink() or not path.is_file() or path.stat().st_size != item["size_bytes"]
                or _digest_file(path, max_bytes=item["size_bytes"]) != item["sha256"]):
            raise RuntimeError("runtime assembly input differs from its lock")
    expansion = expansion_preflight(target, spec)
    root.mkdir(mode=0o700)
    extract_owned_archive(target / spec["interpreter_archive"], root,
        max_files=spec["max_expanded_files"], max_bytes=spec["max_expanded_bytes"])
    if spec["support_archive"]:
        extract_owned_archive(target / spec["support_archive"], root,
            max_files=spec["max_expanded_files"], max_bytes=spec["max_expanded_bytes"])
    if spec.get("installer_archive"):
        extract_owned_archive(target / spec["installer_archive"], root / "installer",
            max_files=spec["max_expanded_files"], max_bytes=spec["max_expanded_bytes"])
        installer = root / spec["installer_path"]
    else:
        installer = target / spec["installer_path"]
    if not installer.is_file() or not installer.resolve().is_relative_to(target):
        raise RuntimeError("owned runtime installer is unavailable")
    python = root / spec["interpreter_path"]
    # A standalone interpreter discovers its own prefix. No pyvenv.cfg and no
    # absolute-path activation script may bind the runtime to a staging path.
    if not python.is_file() or not python.resolve().is_relative_to(root):
        raise RuntimeError("owned runtime interpreter is unavailable")
    environment = dict(os.environ)
    environment.update(PYTHONPATH="", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
        UV_OFFLINE="1", UV_PYTHON_DOWNLOADS="never", UV_NO_PROGRESS="1",
        UV_CACHE_DIR=str(target / ".assembly-cache"), UV_LINK_MODE="hardlink",
        UV_CONCURRENT_DOWNLOADS="1", UV_CONCURRENT_BUILDS="1", UV_CONCURRENT_INSTALLS="1",
        CUDA_VISIBLE_DEVICES="", VLLM_PLUGINS="", OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2")
    subprocess.run([str(installer), "pip", "sync", "--python", str(python),
        "--system", "--offline", "--no-index", "--find-links", str(target / spec["wheel_directory"]),
        "--require-hashes", "--only-binary", ":all:", "--strict", "--no-config",
        str(target / spec["requirements_path"])], env=environment, check=True,
        timeout=spec["timeout_seconds"], stdin=subprocess.DEVNULL)
    if spec.get("post_install") == "hyperqwen-vllm-patches-v1":
        from agent_rocko.hyperqwen_release_preparation import apply_patches
        apply_patches(root, timeout_seconds=spec["timeout_seconds"])
    probe = (
        "import importlib.metadata as m,json,re,sys; "
        "print(json.dumps({'python':'.'.join(map(str,sys.version_info[:3])),"
        "'prefix':sys.prefix,'base_prefix':sys.base_prefix,"
        "'packages':{re.sub(r'[-_.]+','-',d.metadata['Name']).lower():d.version for d in m.distributions()},"
        "'entry_points':[{'package':d.metadata['Name'],'group':e.group,'name':e.name} "
        "for d in m.distributions() for e in d.entry_points if e.group in ('console_scripts','gui_scripts')]},sort_keys=True))"
    )
    if spec["engine"] == "strata":
        # Probe the actual owned ABI before any expensive model load. Package
        # version equality alone misses Python-version dependency markers.
        probe = ("from jsonschema import validators; "
                 "validators.Draft202012Validator.check_schema({'type':'object'}); "
                 "import numpy,jinja2,regex,psutil; " + probe)
    try:
        result = subprocess.run([str(python), "-I", "-B", "-c", probe], env=environment,
            check=True, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or b"").decode("utf-8", "replace")[-4096:]
        raise RuntimeError("owned runtime import/metadata probe failed: " + detail) from error
    observed = json.loads(result.stdout)
    validate_assembled_environment(observed, lock, root)
    portable_entrypoints(python, observed["entry_points"])
    if (target / ".assembly-cache").exists():
        shutil.rmtree(target / ".assembly-cache", ignore_errors=False)
    manifest, _ = tree_manifest(root, spec)
    result = {"schema_version": 1, "lock_sha256": component_pack_lock_sha256(lock),
              "python": observed["python"], "packages": observed["packages"], "tree": manifest}
    encoded = (json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise RuntimeError("assembled runtime manifest exceeds its bound")
    with (root / "runtime-manifest.json").open("xb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    print(json.dumps({"python": observed["python"], "packages": len(observed["packages"]),
                      "files": len(manifest["files"]), "bytes": manifest["total_bytes"],
                      "expansion": expansion}))


if __name__ == "__main__":
    assemble(Path(sys.argv[1]))
