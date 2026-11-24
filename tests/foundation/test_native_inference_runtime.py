"""On-demand native packs: exact members, integrity, relocation and refusal."""

from io import BytesIO
import hashlib
import json
import subprocess
import tarfile
import zipfile

import pytest

from agent_rocko.component_transaction import ComponentDriverError
from agent_rocko.native_inference_runtime import assemble, validate_spec, verify_runtime


def _fixture(tmp_path, monkeypatch, *, archive_format="zip", changed=None):
    data = b"qualified-native-binary\x00\xff"
    archive_path = tmp_path / "input.bin"
    if archive_format == "zip":
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("vendor/tool", data if changed is None else changed)
            archive.writestr("../unselected-escape", b"must never extract")
    else:
        with tarfile.open(archive_path, "w:gz") as archive:
            for name, content in (
                ("vendor/tool", data),
                ("../unselected-escape", b"unused"),
            ):
                info = tarfile.TarInfo(name)
                info.size = len(content)
                archive.addfile(info, BytesIO(content))
    member = {
        "source": "vendor/tool",
        "path": "bin/tool",
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "mode": 0o500,
    }
    spec = {
        "engine": "tqllm",
        "archives": [
            {"file": "input.bin", "format": archive_format, "members": [member]}
        ],
        "copies": [],
        "probe": {
            "path": "bin/tool",
            "arguments": ["--help"],
            "contains": "qualified help",
            "returncodes": [0],
        },
        "max_expanded_bytes": 1024,
        "max_expanded_files": 16,
        "timeout_seconds": 30,
    }
    lock = {
        "entry_id": "inference.tqllm",
        "isolated_runtime": spec,
        "python": {
            "version": "3.14.7",
            "installation_mode": "direct",
            "virtual_environment": False,
        },
        "files": [
            {
                "relative_path": "input.bin",
                "size_bytes": archive_path.stat().st_size,
                "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
            }
        ],
    }
    sbom = b'{"bomFormat":"CycloneDX"}\n'
    (tmp_path / "sbom.json").write_bytes(sbom)
    lock["files"].append(
        {
            "relative_path": "sbom.json",
            "size_bytes": len(sbom),
            "sha256": hashlib.sha256(sbom).hexdigest(),
        }
    )
    for row in lock["files"]:
        row.update(
            media_type="application/octet-stream",
            role="sbom" if row["relative_path"] == "sbom.json" else "content",
            license_id="native-notices",
            executable=False,
            source_uri="https://example.invalid/" + row["relative_path"],
        )
    lock.update(
        schema_version=1,
        entry_category="component",
        version="1.0.0",
        ref="fixture",
        activation="native_inference_runtime",
        gpu_execution_required=False,
        qualification_evidence_sha256="0" * 64,
        licenses=[
            {
                "id": "native-notices",
                "spdx_expression": "MIT",
                "acceptance_required": False,
                "notice_sha256": None,
            }
        ],
        sbom={
            "file": "sbom.json",
            "format": "cyclonedx-json",
            "sha256": hashlib.sha256(sbom).hexdigest(),
        },
    )
    calls = []

    def probe(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, b"qualified help")

    monkeypatch.setattr("agent_rocko.native_inference_runtime.subprocess.run", probe)
    return lock, calls


def test_native_probe_failure_retains_bounded_actual_exit_and_loader_detail(tmp_path, monkeypatch):
    lock, _ = _fixture(tmp_path, monkeypatch)
    output = b"x" * 3000 + b"missing libvendor.so"
    monkeypatch.setattr("agent_rocko.native_inference_runtime.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 127, output))
    with pytest.raises(ComponentDriverError, match=r"exit 127.*missing libvendor.so") as error:
        assemble(tmp_path, lock)
    assert len(str(error.value)) < 2200


@pytest.mark.parametrize("archive_format", ["zip", "tar.gz"])
def test_exact_native_members_relocate_and_reuse_without_probe_reexecution(
    tmp_path, monkeypatch, archive_format
):
    target = tmp_path / "first"
    target.mkdir()
    lock, calls = _fixture(target, monkeypatch, archive_format=archive_format)
    proof = assemble(target, lock)
    assert len(calls) == 1 and calls[0][1]["env"]["CUDA_VISIBLE_DEVICES"] == ""
    assert not (tmp_path / "unselected-escape").exists()
    moved = tmp_path / "moved"
    target.rename(moved)
    observed, _ = verify_runtime(
        moved, lock, expected_manifest_sha256=proof["manifest_sha256"]
    )
    assert observed == proof and assemble(moved, lock) == proof and len(calls) == 1
    path = moved / "runtime/bin/tool"
    path.chmod(0o600)
    path.write_bytes(b"x" * len(path.read_bytes()))
    with pytest.raises(ComponentDriverError, match="exact lock"):
        verify_runtime(moved, lock, expected_manifest_sha256=proof["manifest_sha256"])


@pytest.mark.parametrize(
    "changed", [b"wrong size", b"X" * len(b"qualified-native-binary\x00\xff")]
)
def test_bad_native_member_never_runs_probe_or_publishes_manifest(
    tmp_path, monkeypatch, changed
):
    lock, calls = _fixture(tmp_path, monkeypatch, changed=changed)
    with pytest.raises(ComponentDriverError):
        assemble(tmp_path, lock)
    assert not calls and not (tmp_path / "runtime/runtime-manifest.json").exists()


@pytest.mark.parametrize(
    "path", ["../escape", "/absolute", "bin/../escape", "runtime-manifest.json"]
)
def test_native_member_paths_cannot_escape_or_replace_proof(
    tmp_path, monkeypatch, path
):
    lock, _ = _fixture(tmp_path, monkeypatch)
    lock["isolated_runtime"]["archives"][0]["members"][0]["path"] = path
    with pytest.raises(ComponentDriverError):
        validate_spec(
            lock["isolated_runtime"], files=lock["files"], python=lock["python"]
        )


def test_native_tar_links_are_refused_and_partial_assembly_is_not_reused(
    tmp_path, monkeypatch
):
    lock, calls = _fixture(tmp_path, monkeypatch, archive_format="tar.gz")
    with tarfile.open(tmp_path / "input.bin", "w:gz") as archive:
        info = tarfile.TarInfo("vendor/tool")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        archive.addfile(info)
    with pytest.raises(ComponentDriverError, match="TAR member differs"):
        assemble(tmp_path, lock)
    with pytest.raises((FileNotFoundError, ComponentDriverError)):
        assemble(tmp_path, lock)
    assert not calls


def test_native_manifest_cannot_be_replaced_with_another_valid_tree(
    tmp_path, monkeypatch
):
    lock, _ = _fixture(tmp_path, monkeypatch)
    proof = assemble(tmp_path, lock)
    path = tmp_path / "runtime/runtime-manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["tree"]["total_bytes"] += 1
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ComponentDriverError, match="assembly proof"):
        verify_runtime(
            tmp_path, lock, expected_manifest_sha256=proof["manifest_sha256"]
        )


def test_native_recovery_cannot_accept_a_self_consistent_rewritten_manifest(
    tmp_path, monkeypatch
):
    from agent_rocko.isolated_python_runtime import tree_manifest

    lock, _ = _fixture(tmp_path, monkeypatch)
    assemble(tmp_path, lock)
    binary = tmp_path / "runtime/bin/tool"
    binary.chmod(0o600)
    binary.write_bytes(b"forged")
    manifest_path = tmp_path / "runtime/runtime-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["tree"] = tree_manifest(tmp_path / "runtime", lock["isolated_runtime"])[0]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ComponentDriverError, match="exact lock"):
        assemble(tmp_path, lock)


@pytest.mark.parametrize("count", [1, 2])
def test_native_entry_bound_includes_parent_directories_and_generated_manifest(
    tmp_path, monkeypatch, count
):
    lock, calls = _fixture(tmp_path, monkeypatch)
    lock["isolated_runtime"]["max_expanded_files"] = count
    with pytest.raises(ComponentDriverError, match="expanded bounds"):
        assemble(tmp_path, lock)
    assert not calls and not (tmp_path / "runtime").exists()
