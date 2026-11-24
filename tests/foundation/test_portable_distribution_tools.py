"""Portable-distribution build tools: release manifests, rootfs slimming and layer sizing."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "packaging" / "distribution"


def _run(*args, check=True):
    result = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True)
    if check and result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return result


def _tar(path, files, mode="w"):
    with tarfile.open(path, mode) as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))


def test_release_build_splits_verifies_joins_and_detects_tampering(tmp_path):
    app = tmp_path / "app.tar"
    base = tmp_path / "rootfs.tar.gz"
    app.write_bytes(bytes(range(256)) * 20)          # 5120 bytes
    base.write_bytes(b"base" * 1000)                 # 4000 bytes
    out = tmp_path / "release"
    _run(TOOLS / "release_manifest.py", "build", "--release-id", "ar-test-1", "--out", out,
         "--part-bytes", "2000", "--layer", f"id=app,kind=app,path={app},requires=",
         "--layer", f"id=base,kind=rootfs-base,path={base},requires=app")
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    assert [len(layer["parts"]) for layer in manifest["layers"]] == [3, 2]
    assert all(part["bytes"] <= 2000 for layer in manifest["layers"] for part in layer["parts"])
    index = (out / "release.index").read_bytes()
    assert hashlib.sha256(index).hexdigest() == manifest["index_sha256"]
    assert index.startswith(b"format\t1\nrelease\tar-test-1\nlayer\tapp\tapp\tstartup\tapp.tar\t5120\t")
    assert _run(TOOLS / "release_manifest.py", "verify", out).returncode == 0
    joined = tmp_path / "joined.tar"
    _run(TOOLS / "release_manifest.py", "join", out, "app", joined)
    assert joined.read_bytes() == app.read_bytes()
    part = out / manifest["layers"][1]["parts"][0]["file"]
    part.write_bytes(b"X" + part.read_bytes()[1:])
    tampered = _run(TOOLS / "release_manifest.py", "verify", out, check=False)
    assert tampered.returncode == 1 and "base.part000 differs" in tampered.stdout


def test_release_rejects_forward_requirements_and_oversized_parts(tmp_path):
    layer = tmp_path / "x.tar"
    layer.write_bytes(b"x")
    forward = _run(TOOLS / "release_manifest.py", "build", "--release-id", "r", "--out", tmp_path / "o",
                   "--layer", f"id=app,kind=app,path={layer},requires=base",
                   "--layer", f"id=base,kind=rootfs-base,path={layer},requires=", check=False)
    assert forward.returncode != 0 and "listed before" in forward.stderr
    oversized = _run(TOOLS / "release_manifest.py", "build", "--release-id", "r", "--out", tmp_path / "o",
                     "--part-bytes", str(2 * 1024**3), "--layer", f"id=app,kind=app,path={layer},requires=",
                     check=False)
    assert oversized.returncode != 0


def test_embed_appends_verifiable_payload_trailer(tmp_path):
    exe = tmp_path / "setup.exe"
    exe.write_bytes(b"MZ-stand-in")
    payload = tmp_path / "app.tar.gz"
    payload.write_bytes(b"payload-bytes" * 10)
    out = tmp_path / "AgentRockoSetup.exe"
    _run(TOOLS / "release_manifest.py", "embed", "--exe", exe, "--payload", payload, "--out", out)
    data = out.read_bytes()
    trailer = data[-184:]
    assert trailer[:8] == b"ARSETUP1"
    offset = int.from_bytes(trailer[8:16], "little")
    size = int.from_bytes(trailer[16:24], "little")
    assert data[:offset] == exe.read_bytes() and data[offset:offset + size] == payload.read_bytes()
    assert trailer[24:88].decode() == hashlib.sha256(payload.read_bytes()).hexdigest()
    assert trailer[88:].rstrip(b"\0") == b"app.tar.gz"


def test_slim_hardlinks_identical_files_and_applies_only_enabled_rules(tmp_path):
    rootfs = tmp_path / "rootfs.tar"
    big = b"W" * 8192
    site = "usr/local/lib/python3.14/site-packages"
    _tar(rootfs, {
        "usr/local/agent_rocko_config/product/python-wheels/a.whl": big,
        "usr/local/share/agent-rocko/source/config/product/python-wheels/a.whl": big,
        f"{site}/pandas/tests/test_x.py": b"T" * 5000,
        f"{site}/torch/testing/_internal.py": b"K" * 5000,
        "usr/local/lib/libpython3.14.a": b"S" * 6000,
        "etc/hostname": b"rocko\n",
    })
    report = tmp_path / "report.json"
    slim = tmp_path / "slim.tar.gz"
    _run(TOOLS / "rootfs_slim.py", rootfs, "--report", report, "--enable", "package-test-suites",
         "--output", slim)
    facts = json.loads(report.read_text(encoding="utf-8"))
    assert facts["hardlink_dedupe"]["bytes_saved"] == len(big)
    assert facts["removal_rules_measured"]["static-libpython"]["bytes"] == 6000
    assert facts["output"]["removed_bytes"] == {"package-test-suites": 5000}
    extracted = tmp_path / "extracted"
    with tarfile.open(slim) as archive:
        names = archive.getnames()
        link = archive.getmember("usr/local/share/agent-rocko/source/config/product/python-wheels/a.whl")
        assert link.islnk() and link.linkname == "usr/local/agent_rocko_config/product/python-wheels/a.whl"
        archive.extractall(extracted, filter="tar")
    assert f"{site}/pandas/tests/test_x.py" not in names
    assert f"{site}/torch/testing/_internal.py" in names         # 'testing' packages are kept
    assert "usr/local/lib/libpython3.14.a" in names              # rule measured, not enabled
    copy = extracted / "usr/local/share/agent-rocko/source/config/product/python-wheels/a.whl"
    assert copy.read_bytes() == big


def test_slim_rejects_unknown_rules(tmp_path):
    rootfs = tmp_path / "rootfs.tar"
    _tar(rootfs, {"etc/hostname": b"x"})
    result = _run(TOOLS / "rootfs_slim.py", rootfs, "--report", tmp_path / "r.json", "--enable", "everything",
                  check=False)
    assert result.returncode != 0 and "unknown removal rule" in result.stderr


def test_inventory_attributes_files_to_distributions_and_plans_layers(tmp_path):
    site = "usr/local/lib/python3.14/site-packages"
    metadata = b"Metadata-Version: 2.1\nName: torch\nVersion: 2.13.0\nLicense-Expression: BSD-3-Clause\n"
    rootfs = tmp_path / "rootfs.tar"
    _tar(rootfs, {
        f"{site}/torch-2.13.0.dist-info/METADATA": metadata,
        f"{site}/torch-2.13.0.dist-info/RECORD": b"torch/__init__.py,,\ntorch/lib/big.so,,\n",
        f"{site}/torch-2.13.0.dist-info/WHEEL": b"Wheel-Version: 1.0\nTag: cp314-cp314-manylinux_2_28_x86_64\n",
        f"{site}/torch/__init__.py": b"import x\n",
        f"{site}/torch/lib/big.so": b"\0" * 9000,
        f"{site}/torch/__pycache__/__init__.cpython-314.pyc": b"p" * 100,
        "usr/bin/bash": b"b" * 700,
    })
    inventory = tmp_path / "inventory.json"
    _run(TOOLS / "rootfs_inventory.py", rootfs, inventory, "--sample-every", "1")
    facts = json.loads(inventory.read_text(encoding="utf-8"))
    torch = facts["distributions"]["torch"]
    assert torch["version"] == "2.13.0" and torch["licence"] == "BSD-3-Clause"
    assert torch["wheel_tags"] == ["cp314-cp314-manylinux_2_28_x86_64"]
    assert torch["bytes"] >= 9000 + 100 + len(metadata)          # pyc attributed by top-level name
    assert facts["unowned_site_packages"] == {}
    assert facts["compression_ratio_estimate"]["gzip"] is not None
    sizes = tmp_path / "layers.json"
    _run(TOOLS / "layer_plan.py", inventory, "--out", sizes)
    layers = {layer["id"]: layer for layer in json.loads(sizes.read_text(encoding="utf-8"))["layers"]}
    assert layers["gpu-core"]["bytes"] == torch["bytes"]
    assert layers["base"]["bytes"] >= 700


@pytest.mark.parametrize("name", ["layer-plan.json", "slim-rules.json"])
def test_distribution_configs_are_valid_json(name):
    data = json.loads((TOOLS / name).read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
