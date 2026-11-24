from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_portable_builder_passes_only_bounded_validated_python_groups():
    builder = (ROOT / "packaging/build-portable.ps1").read_text(encoding="utf-8")

    assert "[string[]]$PythonGroups = @()" in builder
    assert "$PythonGroups.Count -gt 32" in builder
    assert "groupId.Length -gt 128" in builder
    assert "^python\\.[a-z0-9]+(?:[._-][a-z0-9]+)*$" in builder
    assert "$normalizedPythonGroups -ccontains $groupId" in builder
    assert "$normalizedPythonGroups | Sort-Object" in builder
    assert "$pythonGroupValue = [string]::Join(',', $normalizedPythonGroups)" in builder
    assert "PythonGroups cannot contain more than 32 entries" in builder
    assert "PythonGroups contains an invalid shared Python group identifier" in builder
    assert "PythonGroups contains a duplicate shared Python group identifier" in builder


def test_portable_builder_keeps_lean_default_and_uses_fixed_argument_tokens():
    builder = (ROOT / "packaging/build-portable.ps1").read_text(encoding="utf-8")

    assert (
        "$setupArguments += @('bash', \"$linuxStage/packaging/linux/setup.sh\")"
        in builder
    )
    assert "& wsl.exe @setupArguments" in builder
    setup_block = builder[
        builder.index("$setupArguments = @(") : builder.index(
            'if ($setupExitCode -ne 0) {\n        throw "Agent Rocko Linux setup failed',
            builder.index("$setupArguments = @("),
        )
    ]
    # Native stderr warnings must not abort setup: ErrorAction is relaxed only
    # around the Linux setup call, restored in finally, and the exit code decides.
    assert "$ErrorActionPreference = 'Continue'" in setup_block
    assert "$setupExitCode = $LASTEXITCODE" in setup_block
    assert "} finally {\n        $ErrorActionPreference = $priorErrorAction" in setup_block
    assert "Invoke-Expression" not in setup_block
    assert "bash -lc" not in setup_block
    assert "AR_IMAGE_BUILD=1" in setup_block
    refresh_branch = setup_block.split("} elseif ($null -ne $refresh) {", 1)[1].split(
        "} else {", 1
    )[0]
    assert (
        "$setupArguments += @('AR_SOURCE_REFRESH=1', 'AR_IMAGE_BUILD=0', "
        "'AR_PYTHON_GROUPS=', 'AR_ROOTFS_COMPONENT_BUILD_REQUEST=')"
        in refresh_branch
    )
    assert (
        'if ($pythonGroupValue -and ($null -eq $refresh -or $dependencyUpdateMode)) {\n'
        '        $setupArguments += "AR_PYTHON_GROUPS=$pythonGroupValue"'
        in setup_block
    )
    assert "AR_REUSE_QUALIFIED_PYTHON=1" in setup_block
    assert setup_block.index("AR_PYTHON_GROUPS=$pythonGroupValue") < setup_block.index(
        "'bash'"
    )


def test_portable_builder_rejects_python_groups_for_source_only_stage():
    builder = (ROOT / "packaging/build-portable.ps1").read_text(encoding="utf-8")

    guard = "if ($StageOnly -and $normalizedPythonGroups.Count -gt 0)"
    assert guard in builder
    assert (
        "StageOnly cannot activate shared Python groups without building a rootfs"
        in builder
    )
    assert builder.index(guard) < builder.index("Assert-File $hostExe")


def test_portable_builder_has_one_exact_request_receipt_path_without_command_text():
    builder = (ROOT / "packaging/build-portable.ps1").read_text(encoding="utf-8")
    setup = (ROOT / "packaging/linux/setup.sh").read_text(encoding="utf-8")
    assembler = (
        ROOT / "packaging/linux/assemble_shared_python_graph.py"
    ).read_text(encoding="utf-8")
    receipt = (
        ROOT / "packaging/linux/create_rootfs_component_build_receipt.py"
    ).read_text(encoding="utf-8")
    qualifier = (
        ROOT / "packaging/linux/qualify_rootfs_component_candidate.py"
    ).read_text(encoding="utf-8")
    cli = (ROOT / "src/agent_rocko/cli.py").read_text(encoding="utf-8")

    assert "[string]$RootfsBuildRequest = ''" in builder
    assert "[string]$RootfsBuildRequestFileSha256 = ''" in builder
    assert "must be supplied together" in builder
    assert "cannot override an exact RootfsBuildRequest" in builder
    assert "RootfsBuildRequest cannot be a link or reparse point" in builder
    assert "RootfsBuildRequest exact lock changed" in builder
    assert "agent-rocko.portable-rootfs-builder/1" in builder
    assert "AR_ROOTFS_COMPONENT_BUILD_REQUEST=" in builder
    assert "rootfs_component_lifecycle" in builder
    assert "rootfs-component-build-receipt.json" in builder
    assert "create_rootfs_component_build_receipt.py" in builder
    assert "--receipt-candidate-root-base64" in builder
    assert "Invoke-Expression" not in builder
    assert "Invoke-Command" not in builder

    assert (
        'AR_IMMUTABLE_ROOTFS_REQUEST="$AR_INSTALLED_SOURCE/../rootfs-component-build-request.json"'
        in setup
    )
    assert (
        'AR_IMMUTABLE_GRAPH_RECEIPT="$AR_INSTALLED_SOURCE/../shared-python-graph-build.json"'
        in setup
    )
    assert "$AR_STATE_ROOT/shared-python-graph-build.json" not in setup
    assert "--lifecycle-request" in setup
    assert "groups must contain 0..32" in assembler
    assert "if requirements:" in assembler
    assert "selected shared Python groups contain no requirements" not in assembler
    assert "shell=False" in assembler
    assert "create_portable_rootfs_build_receipt" in receipt
    assert "create_rootfs_component_qualification_evidence" in qualifier
    assert '[sys.executable, "-m", "pip", "check"]' in qualifier
    assert "shell=False" in qualifier
    startup_hook = cli.index(
        "rootfs_component_reconciliation = (",
        cli.index("optional_component_state = OptionalComponentStateAuthority("),
    )
    runtime_resolver = cli.index("runtime_resolver=InferenceRuntimeResolver(")
    assert startup_hook < runtime_resolver
    assert 'active_build_id=os.environ.get("AR_BUILD_ID", "")' in cli
