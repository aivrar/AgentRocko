from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging/prune-build-artifacts.ps1"
POWERSHELL = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(
    os.name != "nt" or POWERSHELL is None, reason="Windows PowerShell is required"
)


def _quote(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _powershell(command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _fixture(tmp_path: Path) -> Path:
    script = tmp_path / "repo/packaging/prune-build-artifacts.ps1"
    script.parent.mkdir(parents=True)
    shutil.copyfile(SCRIPT, script)
    return script


def _file(root: Path, name: str, content: bytes = b"keep") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _run(script: Path, *, apply: bool = False) -> dict:
    result = _powershell(f"& {_quote(script)}" + (" -Apply" if apply else ""))
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_retention_preserves_native_and_unknown_generations(tmp_path: Path):
    script = _fixture(tmp_path)
    build = script.parent.parent / "build"
    generations = [
        "AgentRocko-0.1.0-20260901-000000",
        "AgentRocko-0.1.0-20260902-000000",
        "AgentRocko-0.1.0-20260903-000000",
    ]
    for index, name in enumerate(generations):
        artifact = _file(build, f"portable/{name}/artifact", b"abc")
        os.utime(artifact.parent, (1_700_000_000 + index, 1_700_000_000 + index))
    preserved = [
        "native-health197-20260912",
        "native-guardian171-20260912",
        "AgentRocko-native33-v2-20260908",
        "unrecognized-generation",
    ]
    for name in preserved:
        _file(build, f"portable/{name}/artifact")

    preview = _run(script)
    assert {Path(item["path"]).name for item in preview["targets"]} == {
        generations[0]
    }
    assert set(preview["kept_other_portable_generations"]) == set(preserved)
    assert preview["reclaimable_bytes"] == 3
    assert (build / "portable" / generations[0]).exists()

    applied = _run(script, apply=True)
    assert applied["completed"] is True
    assert not (build / "portable" / generations[0]).exists()
    assert all((build / "portable" / name).exists() for name in generations[1:])
    assert all((build / "portable" / name).exists() for name in preserved)


def test_apply_retains_shared_artifacts_and_virtual_disks(tmp_path: Path):
    script = _fixture(tmp_path)
    build = script.parent.parent / "build"
    source = _file(tmp_path, "installed-artifact", b"installed")
    linked = build / "wheel-shared/nested/artifact"
    linked.parent.mkdir(parents=True)
    os.link(source, linked)
    disk = _file(build, "portable-work/importing/ext4.vhdx", b"disk")
    rollback = _file(build, "portable/visible-envelope-pre-current/artifact")
    _file(build, "wheel-unused/one", b"123")
    _file(build, "qualification/unused/two", b"45")

    result = _run(script, apply=True)
    reasons = {Path(item["path"]).name: item["reason"] for item in result["protected_targets"]}
    assert reasons == {"wheel-shared": "linked-artifact", "portable-work": "virtual-disk"}
    assert result["removed_bytes"] == 5
    assert source.read_bytes() == linked.read_bytes() == b"installed"
    assert disk.read_bytes() == b"disk"
    assert rollback.exists()
    assert not (build / "wheel-unused").exists()
    assert not (build / "qualification/unused").exists()


def test_junctions_are_not_traversed_or_deleted(tmp_path: Path):
    script = _fixture(tmp_path)
    build = script.parent.parent / "build"
    outside = _file(tmp_path, "outside/sentinel", b"outside").parent
    nested = build / "wheel-linked/nested"
    nested.parent.mkdir(parents=True)
    result = _powershell(
        f"New-Item -ItemType Junction -Path {_quote(nested)} -Target {_quote(outside)} | Out-Null"
    )
    assert result.returncode == 0, result.stderr

    applied = _run(script, apply=True)
    assert applied["removal_count"] == 0
    assert applied["protected_targets"][0]["reason"] == "linked-artifact"
    assert (outside / "sentinel").read_bytes() == b"outside"
    assert nested.exists()

    # The build directory itself must not redirect deletion into another tree.
    script = _fixture(tmp_path / "redirected")
    build = script.parent.parent / "build"
    result = _powershell(
        f"New-Item -ItemType Junction -Path {_quote(build)} -Target {_quote(outside)} | Out-Null"
    )
    assert result.returncode == 0, result.stderr
    rejected = _powershell(f"& {_quote(script)} -Apply")
    assert rejected.returncode != 0
    assert "Refusing build path through a link or junction" in rejected.stderr
    assert (outside / "sentinel").read_bytes() == b"outside"


def test_registered_wsl_root_is_protected_before_disk_creation(tmp_path: Path):
    build = tmp_path / "build"
    target = _file(build, "portable-work/importing/placeholder").parents[1]
    # Load the helper from its AST without running the pruner or changing the
    # machine's real WSL registrations. The registry snapshot is its input.
    command = f"""
        $ErrorActionPreference = 'Stop'
        $tokens = $null; $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile(
            {_quote(SCRIPT)}, [ref]$tokens, [ref]$errors)
        if ($errors.Count) {{ throw $errors[0].Message }}
        $helper = $ast.Find({{ param($node)
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Get-TreeSummary'
        }}, $false)
        . ([scriptblock]::Create($helper.Extent.Text))
        @(
            (Get-TreeSummary -Path {_quote(target)} -RegisteredWslRoots @({_quote(target / 'importing')}))
            (Get-TreeSummary -Path {_quote(target)} -RegisteredWslRoots @({_quote(target)}))
            (Get-TreeSummary -Path {_quote(target)} -RegisteredWslRoots @({_quote(build / 'portable-work-other')}))
            (Get-TreeSummary -Path {_quote(target)} -RegisteredWslRoots @({_quote(tmp_path)}))
        ) | ConvertTo-Json
    """
    result = _powershell(command)
    assert result.returncode == 0, result.stdout + result.stderr
    summaries = json.loads(result.stdout)
    assert summaries[0]["protected_reason"] == "registered-wsl-root"
    assert summaries[1]["protected_reason"] == "registered-wsl-root"
    # A sibling prefix is unrelated. The installed root can also be the main
    # WSL BasePath; it must not suppress pruning every ordinary build child.
    assert summaries[2]["protected_reason"] is None
    assert summaries[3]["protected_reason"] is None
    assert summaries[2]["bytes"] == 4


def test_copied_current_rollback_and_pending_builds_survive_pruning(tmp_path: Path):
    script = _fixture(tmp_path)
    repo = script.parent.parent
    _file(repo, "guardian-state/active.guard", b"AGENT_ROCKO_GUARDIAN_ACTIVE\t1\nbuild_id\tbuild-current\n")
    _file(repo, "guardian-state/last-transaction.guard", b"AGENT_ROCKO_GUARDIAN_JOURNAL\t1\nprior_build_id\tbuild-rollback\ncandidate_build_id\tbuild-current\nphase\tcompleted\n")
    _file(repo, "guardian-state/transactions/recovery.guard", b"AGENT_ROCKO_GUARDIAN_JOURNAL\t1\nprior_build_id\tbuild-rollback\ncandidate_build_id\tbuild-pending\nphase\trecovery_required\n")
    paths = {}
    for index, identity in enumerate(("current", "rollback", "pending", "obsolete", "newest1", "newest2")):
        name = f"AgentRocko-0.1.0-202609{index + 1:02d}-000000"
        directory = repo / "build/portable" / name
        _file(directory, "guardian-state/active.guard", f"AGENT_ROCKO_GUARDIAN_ACTIVE\t1\nbuild_id\tbuild-{identity}\n".encode())
        _file(directory, "linux/rootfs.tar.gz", b"copied image, no hard links")
        os.utime(directory, (1_700_000_000 + index, 1_700_000_000 + index))
        paths[identity] = directory

    result = _run(script, apply=True)
    assert set(result["retained_build_ids"]) == {"build-current", "build-rollback", "build-pending"}
    assert {Path(row["path"]) for row in result["protected_targets"]} == {paths[key] for key in ("current", "rollback", "pending")}
    assert not paths["obsolete"].exists()
    assert all(path.exists() for key, path in paths.items() if key != "obsolete")


def test_ambiguous_guardian_identity_blocks_cleanup(tmp_path: Path):
    script = _fixture(tmp_path)
    repo = script.parent.parent
    _file(repo, "guardian-state/active.guard", b"truncated guardian state")
    disposable = _file(repo, "build/wheel-unused/sentinel", b"retained until ownership is clear")
    result = _powershell(f"& {_quote(script)} -Apply")
    assert result.returncode != 0
    assert "Unknown guardian retention record" in result.stderr
    assert disposable.exists()
