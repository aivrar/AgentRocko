"""Exercise the exact embedded import initializer without importing any WSL distro."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest


SOURCE = Path(__file__).resolve().parents[2] / "native/windows_host/src/bridge/imported_image.h"
SCRIPT = "".join(ast.literal_eval(value) for value in re.findall(
    r'"(?:[^"\\]|\\.)*"', SOURCE.read_text(encoding="utf-8")
))
BUILD_ID = "build-" + "a" * 64


def initialize(path: Path, build_id: str = BUILD_ID):
    manifest = path.parent / "artifact-manifest.json"
    if not manifest.exists():
        manifest.write_text(json.dumps({"schema_version": "1.0.0", "product": "agent-rocko", "rootfs_sha256": "a" * 64}), encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-I", "-B", "-c", SCRIPT, str(path), str(manifest), build_id],
        capture_output=True, text=True, timeout=10, check=False,
    )


def test_import_initializer_is_atomic_idempotent_and_only_sets_identity(tmp_path):
    installed_source = tmp_path / "qualified-source.py"
    installed_source.write_bytes(b"qualified immutable source\n")
    target = tmp_path / "agent-rocko-build-id"
    first = initialize(target)
    assert first.returncode == 0, first.stderr
    assert target.read_bytes() == (BUILD_ID + "\n").encode("ascii")
    initial = target.stat()
    second = initialize(target)
    assert second.returncode == 0, second.stderr
    assert target.stat().st_ino == initial.st_ino
    assert target.stat().st_mtime_ns == initial.st_mtime_ns
    assert installed_source.read_bytes() == b"qualified immutable source\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["agent-rocko-build-id", "artifact-manifest.json", "qualified-source.py"]


@pytest.mark.parametrize("payload", [b"build-other\n", b"", b"a" * 258])
def test_import_initializer_refuses_existing_unproved_marker_without_overwrite(tmp_path, payload):
    target = tmp_path / "agent-rocko-build-id"
    target.write_bytes(payload)
    result = initialize(target)
    assert result.returncode != 0
    assert target.read_bytes() == payload


def test_import_initializer_refuses_marker_directory(tmp_path):
    target = tmp_path / "agent-rocko-build-id"
    target.mkdir()
    assert initialize(target).returncode != 0
    assert target.is_dir()


def test_import_initializer_refuses_link_even_to_exact_identity(tmp_path):
    original = tmp_path / "original"
    original.write_bytes((BUILD_ID + "\n").encode("ascii"))
    target = tmp_path / "agent-rocko-build-id"
    try:
        target.symlink_to(original)
    except OSError as error:
        pytest.skip(f"OS does not permit creating test symlink: {error}")
    assert initialize(target).returncode != 0
    assert target.is_symlink()
    assert original.read_bytes() == (BUILD_ID + "\n").encode("ascii")


@pytest.mark.parametrize("identity", ["release-0.1.0", "build-" + "A" * 64, BUILD_ID + "\n"])
def test_import_initializer_requires_exact_rootfs_identity_before_writes(tmp_path, identity):
    assert initialize(tmp_path / "agent-rocko-build-id", identity).returncode != 0
    assert not (tmp_path / "agent-rocko-build-id").exists()


@pytest.mark.parametrize("defect", ["different_product", "different_rootfs", "malformed", "oversized"])
def test_import_initializer_rejects_unbound_envelope_before_writes(tmp_path, defect):
    value = {"schema_version": "1.0.0", "product": "agent-rocko", "rootfs_sha256": "a" * 64}
    if defect == "different_product":
        value["product"] = "other-product"
    elif defect == "different_rootfs":
        value["rootfs_sha256"] = "b" * 64
    payload = json.dumps(value) if defect not in {"malformed", "oversized"} else ("{" if defect == "malformed" else " " * 65537)
    manifest = tmp_path / "artifact-manifest.json"
    manifest.write_text(payload, encoding="utf-8")
    assert initialize(tmp_path / "agent-rocko-build-id").returncode != 0
    assert manifest.read_text(encoding="utf-8") == payload
    assert not (tmp_path / "agent-rocko-build-id").exists()
