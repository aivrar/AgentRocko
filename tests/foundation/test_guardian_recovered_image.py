"""Only a caller-verified recovery image may acquire an absent build marker."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "native/windows_guardian/src/recovered_image.py"
BUILD = "build-" + "a" * 64


def initialize(target, build=BUILD):
    return subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), str(target), build],
                          capture_output=True, check=False, timeout=10)


def test_recovered_image_marker_is_atomic_idempotent_and_preserves_other_files(tmp_path):
    target = tmp_path / "build-id"
    neighbor = tmp_path / "retained-state"
    neighbor.write_bytes(b"retained")
    assert initialize(target).returncode == 0
    assert target.read_bytes() == (BUILD + "\n").encode()
    before = target.stat()
    assert initialize(target).returncode == 0
    assert target.stat().st_mtime_ns == before.st_mtime_ns
    assert neighbor.read_bytes() == b"retained"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["build-id", "retained-state"]


@pytest.mark.parametrize("content", [b"", b"build-other\n", b"x" * 4096])
def test_recovered_image_never_overwrites_an_unproved_marker(tmp_path, content):
    target = tmp_path / "build-id"
    target.write_bytes(content)
    assert initialize(target).returncode != 0
    assert target.read_bytes() == content


@pytest.mark.parametrize("build", ["build-other", "build-" + "A" * 64, BUILD + "\n"])
def test_recovered_image_requires_exact_digest_identity(tmp_path, build):
    target = tmp_path / "build-id"
    assert initialize(target, build).returncode != 0
    assert not target.exists()


def test_recovered_image_refuses_marker_links_and_directories(tmp_path):
    target = tmp_path / "build-id"
    target.mkdir()
    assert initialize(target).returncode != 0
    assert target.is_dir()
    original = tmp_path / "original"
    original.write_bytes((BUILD + "\n").encode())
    linked = tmp_path / "linked"
    try:
        linked.symlink_to(original)
    except OSError as error:
        pytest.skip(f"Test symlinks unavailable: {error}")
    assert initialize(linked).returncode != 0
    assert original.read_bytes() == (BUILD + "\n").encode()
