"""Baby step 8 (W1): AR's server entry (agent_rocko.cli) imports nothing beyond the standard library, AR itself and the
core lock, and the core lock is closed under its own requirements. A real child process (python -I) with an import
blocker that lets through only those names; the same child with the six W1 pins taken out shows the old list fails."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest
from packaging.requirements import Requirement

import agent_rocko

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "packaging/linux/requirements/qualified-core-cp314.lock"
SRC = str(Path(agent_rocko.__file__).resolve().parents[1])
W1_ADDED = {"jsonschema", "jsonschema-specifications", "referencing", "rpds-py", "attrs", "packaging"}

CHILD = r"""
import importlib.abc, importlib.metadata, json, os, re, sys
SRC, ALLOWED = sys.argv[1], set(json.loads(sys.argv[2]))
OWN = {name for name in os.listdir(SRC) if os.path.isdir(os.path.join(SRC, name)) and name.isidentifier()}
# AR's own packages: pyproject finds every package under src (agent_rocko, vme_core, ...)
sys.path.insert(0, SRC)
norm = lambda name: re.sub(r"[-_.]+", "-", name).lower()
tops = {top for top, dists in importlib.metadata.packages_distributions().items()
        if any(norm(dist) in ALLOWED for dist in dists)}
tops |= set(sys.stdlib_module_names) | set(sys.builtin_module_names) | OWN
before = {name.partition(".")[0] for name in sys.modules}  # Loaded by site (.pth files) before AR is imported.
blocked = []
class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        top = name.partition(".")[0]
        if top in tops or top.startswith("_sysconfigdata_"):  # The interpreter's own generated stdlib module.
            return None
        blocked.append(top)
        raise ModuleNotFoundError(f"blocked: {name}", name=name)
sys.meta_path.insert(0, Blocker())
error = None
try:
    import agent_rocko.cli
    agent_rocko.cli._load_lazy()  # The import defers the service modules; bind every one `serve` reaches.
except BaseException as caught:
    error = f"{type(caught).__name__}: {caught}"
third_party = sorted({name.partition(".")[0] for name in sys.modules} - before - set(sys.stdlib_module_names)
                     - set(sys.builtin_module_names) - OWN - {"__main__"})
own = sorted(OWN & {name.partition(".")[0] for name in sys.modules})
print(json.dumps({"error": error, "blocked": sorted(set(blocked)), "third_party": third_party, "own": own,
                  "loaded_by_site": sorted(before - set(sys.stdlib_module_names) - set(sys.builtin_module_names))}))
"""


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pins() -> dict[str, str]:
    rows = {}
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, version = line.split("==")
            rows[_norm(name)] = version
    return rows


def _child(allowed) -> dict:
    result = subprocess.run([sys.executable, "-I", "-c", CHILD, SRC, json.dumps(sorted(allowed))],
                            capture_output=True, text=True, timeout=300, check=True)
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_the_server_entry_imports_only_the_standard_library_ar_and_the_core_lock():
    seen = _child(_pins())
    print("W1 closure:", json.dumps(seen))
    # The blocker refuses every import by name outside the allowed names, so no error is the proof. Names it blocked
    # without an error were optional imports their caller catches (listed in the letter); names in third_party that
    # are no distribution's top level (_openssl, _cython_*, cython_runtime) are registered by extension modules
    # themselves, never asked of an import finder.
    assert seen["error"] is None, seen
    assert seen["own"] == ["agent_rocko", "vme_core"] or "vme_core" not in seen["own"], seen


def test_without_the_w1_pins_the_server_entry_does_not_import():
    seen = _child(set(_pins()) - W1_ADDED)
    print("Old core list:", json.dumps(seen))
    assert seen["error"] is not None and re.search(r"blocked: (jsonschema|packaging)", seen["error"]), seen


def test_the_core_lock_is_closed_under_its_own_requirements_here():
    pins, missing, versions = _pins(), [], []
    for name, version in sorted(pins.items()):
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            pytest.fail(f"{name} is not installed in this interpreter; the closure cannot be read here")
        if installed != version:
            versions.append((name, version, installed))
        for text in metadata.requires(name) or []:
            requirement = Requirement(text)
            if requirement.marker is not None and not requirement.marker.evaluate({"extra": ""}):
                continue
            if _norm(requirement.name) not in pins:
                missing.append((name, requirement.name))
    assert missing == [], missing
    if os.environ.get("AR_QUALIFIED_CORE_LOCK_EXACT") == "1" or (
        sys.version_info[:2] == (3, 14) and not os.environ.get("GITHUB_ACTIONS")
    ):
        assert versions == [], versions
