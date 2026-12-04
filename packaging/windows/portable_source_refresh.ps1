# The caller supplies reviewed hashes. This validates input only; no WSL work.
function Read-PortableExactConstraints([string]$Path, [string]$ExpectedSha256) {
    Assert-PortablePlainPath $Path
    if ((Get-Item -LiteralPath $Path).Length -gt 512KB) { throw 'Constraints exceed their byte bound' }
    $bytes = [IO.File]::ReadAllBytes($Path)
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $hash = [BitConverter]::ToString($hasher.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant() }
    finally { $hasher.Dispose() }
    if ($ExpectedSha256 -cnotmatch '^[0-9a-f]{64}$' -or $hash -cne $ExpectedSha256) {
        throw 'Constraints differ from the reviewed request hash'
    }
    $text = (New-Object Text.UTF8Encoding -ArgumentList $false, $true).GetString($bytes)
    $pins = @{}
    foreach ($rawLine in ($text -split '\r?\n')) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith('#')) { continue }
        if ($line -cnotmatch '^([A-Za-z0-9][A-Za-z0-9._-]{0,127})==([0-9][A-Za-z0-9.!+_-]{0,127})$') {
            throw 'Constraints must contain only exact package pins'
        }
        $name = ($Matches[1] -replace '[-_.]+', '-').ToLowerInvariant()
        $version = $Matches[2]
        if ($pins.ContainsKey($name)) { throw "Constraints repeat package: $name" }
        $pins[$name] = $version
        if ($pins.Count -gt 512) { throw 'Constraints exceed their package bound' }
    }
    if (-not $pins.Count) { throw 'Constraints contain no package pins' }
    return $pins
}

function Read-PortableQualifiedBaseInputs {
    [CmdletBinding()]
    param(
        [string]$BaseCandidate, [string]$BaseBuildReceiptSha256,
        [string]$BaseRelocatedEvidence, [string]$BaseRelocatedEvidenceSha256,
        [string]$QualifiedSource, [string]$QualifiedSourceManifest,
        [string]$QualifiedSourceManifestSha256, [string]$SourceQualificationReceipt,
        [string]$SourceQualificationReceiptSha256,
        [string]$NativeBuildReceipt, [string]$NativeBuildReceiptSha256,
        [string]$NativeSourceRoot = '', [string]$NativeRuntimeExe = '',
        [string]$NativeWebViewDll = '',
        [string]$GuardianBundle = '', [string]$GuardianBundleSha256 = '',
        [ValidateSet('SourceRefresh', 'DependencyUpdate')][string]$Mode = 'SourceRefresh',
        [string]$NewBuildRequest = '', [string]$NewBuildRequestSha256 = ''
    )
    $nativeInputs = @($NativeSourceRoot, $NativeRuntimeExe, $NativeWebViewDll)
    $nativeInputCount = @($nativeInputs | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }).Count
    if ($nativeInputCount -ne 0 -and $nativeInputCount -ne 3) {
        throw 'NativeSourceRoot, NativeRuntimeExe and NativeWebViewDll must be supplied together'
    }
    Assert-PortablePlainPath $BaseCandidate
    Assert-PortablePlainPath $QualifiedSource
    $base = [IO.Path]::GetFullPath($BaseCandidate)
    $source = [IO.Path]::GetFullPath($QualifiedSource)
    if ($source -eq $base -or $source.StartsWith($base + [IO.Path]::DirectorySeparatorChar)) {
        throw 'Frozen source must be separate from the completed base candidate'
    }
    $receipt = Read-PortableJson (Join-Path $base 'rootfs-component-build-receipt.json') $BaseBuildReceiptSha256
    if ($receipt.schema_version -ne 1 -or $receipt.portable_envelope_built -ne $true -or
        $receipt.rootfs_sha256 -cnotmatch '^[0-9a-f]{64}$' -or
        $receipt.candidate_build_id -cne ('build-' + $receipt.rootfs_sha256)) {
        throw 'Source refresh requires a completed exact portable build receipt'
    }
    $required = @('AgentRockoRuntime.exe', 'app.json', 'artifact-manifest.json',
        'linux/rootfs.setup_hash', 'linux/rootfs.tar.gz', 'webview.dll')
    $seen = @{}
    foreach ($row in $receipt.candidate_manifest.files) {
        Assert-PortableRelativePath $row.relative_path
        if ($row.relative_path -cnotin $required -or $seen.ContainsKey($row.relative_path)) {
            throw 'Base receipt has an unexpected or duplicate envelope member'
        }
        $seen[$row.relative_path] = $true
        $path = Join-Path $base $row.relative_path
        if ((Get-PortableFileHash $path) -cne $row.sha256 -or (Get-Item -LiteralPath $path).Length -ne $row.bytes) {
            throw "Base envelope differs from completed build: $($row.relative_path)"
        }
        if ($row.relative_path -ceq 'linux/rootfs.tar.gz' -and $row.sha256 -cne $receipt.rootfs_sha256) {
            throw 'Base rootfs identities disagree'
        }
    }
    if ($seen.Count -ne $required.Count) { throw 'Base receipt envelope is incomplete' }
    $envelope = Read-PortableJson (Join-Path $base 'artifact-manifest.json') $receipt.artifact_manifest_sha256
    if ($envelope.rootfs_sha256.ToLowerInvariant() -cne $receipt.rootfs_sha256 -or
        (Get-PortableFileHash (Join-Path $base 'AgentRocko.exe')) -cne $envelope.windows_guardian_sha256.ToLowerInvariant()) {
        throw 'Base guardian or rootfs identity differs from the completed envelope'
    }
    $relocated = Read-PortableJson $BaseRelocatedEvidence $BaseRelocatedEvidenceSha256
    if ($Mode -ceq 'SourceRefresh') {
        if ($relocated.status -cne 'passed' -or $relocated.qualification -cne 'agent-rocko-relocated-portable-backend' -or
            $relocated.artifact.sha256.ToLowerInvariant() -cne $receipt.rootfs_sha256) {
            throw 'Base relocated evidence does not bind the completed image'
        }
    } else {
        if ($relocated.status -cne 'passed' -or
            $relocated.qualifier_id -cne 'agent-rocko.rootfs-component-qualifier/1' -or
            $relocated.rootfs_sha256 -cne $receipt.rootfs_sha256 -or
            $relocated.build_receipt_sha256 -cne $receipt.receipt_sha256 -or
            $relocated.candidate_build_id -cne $receipt.candidate_build_id) {
            throw 'Dependency update requires exact independent base qualification'
        }
        foreach ($check in @('fresh_portable','relocated_runtime','pip_check','graph_environment',
            'immutable_request','immutable_graph_receipt','owned_cleanup')) {
            if ($relocated.checks.$check -ne $true) { throw "Base qualification failed required check: $check" }
        }
    }
    $manifest = Read-PortableJson $QualifiedSourceManifest $QualifiedSourceManifestSha256
    $qualification = Read-PortableJson $SourceQualificationReceipt $SourceQualificationReceiptSha256
    if ($qualification.schema_version -ne 1 -or $qualification.status -cne 'qualified' -or
        $qualification.source_manifest_sha256 -cne $QualifiedSourceManifestSha256) {
        throw 'Source qualification must bind the exact supplied source manifest'
    }
    if ($manifest.Count -lt 1 -or $manifest.Count -gt 10000) { throw 'Source manifest exceeds its bound' }
    $sourceFiles = @{}
    $sourceBytes = 0L
    foreach ($row in $manifest) {
        Assert-PortableRelativePath $row.path
        if ($sourceFiles.ContainsKey($row.path) -or $row.sha256 -cnotmatch '^[0-9a-f]{64}$') {
            throw 'Frozen source manifest contains invalid or duplicate members'
        }
        $sourcePath = Join-Path $source $row.path
        $sourceBytes += (Get-Item -LiteralPath $sourcePath).Length
        # Qualified optional engine binaries/wheels now total about 8 GiB.
        # This is the offline runtime payload, not downloaded model storage.
        # Keep a finite bound and verify every member before the builder runs.
        if ($sourceBytes -gt 16GB) { throw 'Frozen source exceeds the supported byte bound' }
        if ((Get-PortableFileHash $sourcePath) -cne $row.sha256) {
            throw "Frozen qualified source changed: $($row.path)"
        }
        $sourceFiles[$row.path] = $row.sha256
    }
    foreach ($path in Get-ChildItem -LiteralPath (Join-Path $source 'src') -Recurse -File) {
        if ($path.Extension -in @('.pyc', '.pyo') -or $path.FullName -match '[\\/]__pycache__[\\/]') { continue }
        $relative = $path.FullName.Substring($source.Length + 1).Replace('\', '/')
        if (-not $sourceFiles.ContainsKey($relative)) {
            throw "Qualified source manifest omits a shipped source file: $relative"
        }
    }
    foreach ($package in Get-ChildItem -LiteralPath (Join-Path $base 'src') -Directory) {
        if (Test-Path -LiteralPath (Join-Path $package.FullName '__init__.py')) {
            $relative = 'src/' + $package.Name + '/__init__.py'
            if (-not $sourceFiles.ContainsKey($relative)) {
                throw "Qualified source manifest omits a shipped package: $($package.Name)"
            }
        }
    }
    # Dependencies, catalog semantics and the installation recipe must remain
    # identical. Refresh only application source; this is not a graph upgrade.
    $preserve = @('pyproject.toml', 'config/product/optional-components.json',
        'config/product/shared-python-graph.json')
    $requestPath = Join-Path $base 'rootfs-component-build-request.json'
    $request = Read-PortableJson $requestPath $receipt.immutable_request_sha256
    $null = Read-PortableJson (Join-Path $base 'rootfs-component-graph-receipt.json') $receipt.immutable_graph_receipt_sha256
    if ($Mode -ceq 'DependencyUpdate') {
        $updated = Read-PortableJson $NewBuildRequest $NewBuildRequestSha256 1MB
        if ($updated.request_sha256 -ceq $request.request_sha256 -or
            $updated.builder_entrypoint -cne 'packaging/build-portable.ps1' -or
            $updated.builder_id -cne 'agent-rocko.portable-rootfs-builder/1') {
            throw 'Dependency update requires a newly reviewed fixed-builder request'
        }
        foreach ($group in $request.shared_python_group_ids) {
            if ($updated.shared_python_group_ids -cnotcontains $group) {
                throw "Dependency update cannot remove an existing group: $group"
            }
        }
        $preserve = @('packaging/linux/requirements/qualified-core-cp314.lock')
        foreach ($lock in $request.exact_lock_hashes) {
            $rows = @($updated.exact_lock_hashes | Where-Object { $_.owner_id -ceq $lock.owner_id })
            if ($rows.Count -ne 1 -or $rows[0].relative_path -cne $lock.relative_path) {
                throw "Dependency update cannot migrate an existing graph lock: $($lock.owner_id)"
            }
            if ($lock.owner_id -ceq 'shared-python.constraints') {
                if ($lock.relative_path -cne 'packaging/linux/requirements/qualified-foundation-cp314.lock' -or
                    -not $sourceFiles.ContainsKey($lock.relative_path) -or
                    $sourceFiles[$lock.relative_path] -cne $rows[0].sha256) {
                    throw 'Dependency update constraints identity differs from qualified source'
                }
                $beforePins = Read-PortableExactConstraints (Join-Path $base $lock.relative_path) $lock.sha256
                $afterPins = Read-PortableExactConstraints (Join-Path $source $lock.relative_path) $rows[0].sha256
                foreach ($name in $beforePins.Keys) {
                    if (-not $afterPins.ContainsKey($name) -or $afterPins[$name] -cne $beforePins[$name]) {
                        throw "Dependency update cannot migrate or remove a retained constraint: $name"
                    }
                }
                continue
            }
            if ($rows[0].sha256 -cne $lock.sha256) {
                throw "Dependency update cannot migrate an existing graph lock: $($lock.owner_id)"
            }
            $preserve += $lock.relative_path
        }
        if (-not $sourceFiles.ContainsKey('packaging/linux/verify_dependency_update.py')) {
            throw 'Qualified dependency update recipe is missing'
        }
    } else {
    foreach ($row in $request.exact_lock_hashes) { $preserve += $row.relative_path }
    foreach ($row in $request.component_request.dependency_identities) {
        Assert-PortableRelativePath $row.source
        if ($row.kind -cne 'bundled_source') {
            $preserve += $row.source
            continue
        }
        # Only request-bound payloads are immutable dependency inputs. Other
        # qualified AR-owned engine code (such as the Comfy bridge) may evolve.
        $tree = Join-Path $base $row.source
        Assert-PortablePlainPath $tree
        $treeFiles = @()
        foreach ($path in Get-ChildItem -LiteralPath $tree -Recurse -File) {
            if ($path.Extension -notin @('.pyc', '.pyo') -and $path.FullName -notmatch '[\\/]__pycache__[\\/]') {
                $treeFiles += $path.FullName.Substring($base.Length + 1).Replace('\', '/')
            }
        }
        $prefix = $row.source + '/'
        $qualifiedMembers = @($sourceFiles.Keys | Where-Object { $_.StartsWith($prefix, [StringComparison]::Ordinal) })
        if (-not $treeFiles.Count -or $qualifiedMembers.Count -ne $treeFiles.Count) {
            throw "Source refresh cannot add or remove request-bound payloads: $($row.source)"
        }
        $preserve += $treeFiles
    }
    }
    foreach ($relative in @('agent-rocko.sh', 'packaging/linux/container_entry.sh',
            'packaging/linux/setup.sh', 'packaging/linux/verify_source_refresh.py')) {
        if (-not $sourceFiles.ContainsKey($relative)) { throw "Qualified refresh recipe is missing: $relative" }
    }
    foreach ($relative in ($preserve | Select-Object -Unique)) {
        Assert-PortableRelativePath $relative
        if (-not $sourceFiles.ContainsKey($relative) -or
            $sourceFiles[$relative] -cne (Get-PortableFileHash (Join-Path $base $relative))) {
            throw "Source refresh would change a dependency or install contract: $relative"
        }
    }
    $nativeReplaced = $nativeInputCount -eq 3
    $nativeRoot = if ($nativeReplaced) { [IO.Path]::GetFullPath($NativeSourceRoot) } else { $base }
    $runtimeExe = if ($nativeReplaced) { [IO.Path]::GetFullPath($NativeRuntimeExe) } else { Join-Path $base 'AgentRockoRuntime.exe' }
    $webViewDll = if ($nativeReplaced) { [IO.Path]::GetFullPath($NativeWebViewDll) } else { Join-Path $base 'webview.dll' }
    $nativeHash = Get-PortableFileHash $NativeBuildReceipt
    if ($nativeHash -cne $NativeBuildReceiptSha256) { throw 'Native receipt differs from reviewed hash' }
    if ((Assert-NativeBuildIdentity $NativeBuildReceipt $nativeRoot $runtimeExe $webViewDll) -cne $nativeHash) {
        throw 'Native receipt changed during identity validation'
    }
    $nativeReceiptValue = Read-PortableJson $NativeBuildReceipt $nativeHash
    $nativeFiles = @{}
    foreach ($row in $nativeReceiptValue.source_files) { $nativeFiles[$row.path] = $row.sha256 }
    $guardianReplaced = -not [string]::IsNullOrWhiteSpace($GuardianBundle)
    if ($guardianReplaced -ne (-not [string]::IsNullOrWhiteSpace($GuardianBundleSha256))) {
        throw 'GuardianBundle and its reviewed manifest hash must be supplied together'
    }
    $guardianRoot = $base
    $guardianExe = Join-Path $base 'AgentRocko.exe'
    $guardianFiles = @{}
    if ($guardianReplaced) {
        Assert-PortablePlainPath $GuardianBundle
        $guardianRoot = [IO.Path]::GetFullPath($GuardianBundle)
        $guardianRelease = Read-PortableJson (Join-Path $guardianRoot 'qualification.json') $GuardianBundleSha256
        $guardianProof = Read-PortableJson (Join-Path $guardianRoot 'native-qualification.json') $guardianRelease.qualification_sha256
        $guardianExe = Join-Path $guardianRoot 'AgentRocko.exe'
        $guardianHash = Get-PortableFileHash $guardianExe
        if ($guardianRelease.schema_version -ne 1 -or $guardianProof.status -cne 'passed' -or
            $guardianRelease.binary.guardian_id -cne 'agent-rocko.windows-guardian/1' -or
            $guardianProof.guardian.sha256 -cne $guardianHash -or
            $guardianRelease.binary.sha256 -cne $guardianHash -or
            $guardianRelease.binary.bytes -ne (Get-Item -LiteralPath $guardianExe).Length) {
            throw 'Guardian binary differs from its exact native qualification'
        }
        foreach ($row in $guardianRelease.source_files) {
            Assert-PortableRelativePath $row.path
            if (-not $row.path.StartsWith('native/windows_guardian/', [StringComparison]::Ordinal) -or
                $row.path -match '(^|/)__pycache__/|\.(pyc|pyo)$' -or $guardianFiles.ContainsKey($row.path)) {
                throw 'Guardian qualification has an unexpected or duplicate source member'
            }
            if (-not $sourceFiles.ContainsKey($row.path) -or $sourceFiles[$row.path] -cne $row.sha256 -or
                (Get-PortableFileHash (Join-Path $guardianRoot $row.path)) -cne $row.sha256) {
                throw "Guardian source differs from its compiled qualification: $($row.path)"
            }
            $guardianFiles[$row.path] = $row.sha256
        }
        $selectedGuardianFiles = @($sourceFiles.Keys | Where-Object { $_.StartsWith('native/windows_guardian/', [StringComparison]::Ordinal) })
        if ($guardianFiles.Count -lt 3 -or $selectedGuardianFiles.Count -ne $guardianFiles.Count) {
            throw 'Guardian compiled source set is incomplete'
        }
        foreach ($required in @('native/windows_guardian/Cargo.toml', 'native/windows_guardian/Cargo.lock', 'native/windows_guardian/src/main.rs')) {
            if (-not $guardianFiles.ContainsKey($required)) { throw "Guardian compiled source is missing: $required" }
        }
    }
    $substitutions = @('native/ from completed candidate',
        'native-host-build-receipt.json from tested binary receipt',
        'artifact-manifest.json regenerated for new exported image')
    if ($nativeReplaced) {
        $substitutions[0] = 'native/windows_guardian from completed candidate; native/windows_host from exact tested host receipt'
        $substitutions += 'AgentRockoRuntime.exe and webview.dll from exact tested native host build'
    }
    $provenance = [ordered]@{
            schema_version = 1; mode = 'qualified-source-refresh';
            base_rootfs_sha256 = $receipt.rootfs_sha256;
            base_build_receipt_sha256 = $BaseBuildReceiptSha256;
            base_relocated_evidence_sha256 = $BaseRelocatedEvidenceSha256;
            source_manifest_sha256 = $QualifiedSourceManifestSha256;
            source_qualification_receipt_sha256 = $SourceQualificationReceiptSha256;
            native_build_receipt_sha256 = $nativeHash;
            native_host_replaced = $nativeReplaced;
            base_native_runtime_sha256 = Get-PortableFileHash (Join-Path $base 'AgentRockoRuntime.exe');
            selected_native_runtime_sha256 = Get-PortableFileHash $runtimeExe;
            selected_native_webview_sha256 = Get-PortableFileHash $webViewDll;
            unchanged_guardian_sha256 = $envelope.windows_guardian_sha256.ToLowerInvariant();
            dependency_rebuild_performed = $false;
            generated_source_metadata_excluded = @('src/*.egg-info/**');
            substitutions = $substitutions
    }
    if ($guardianReplaced) {
        $provenance.Remove('unchanged_guardian_sha256')
        $provenance['guardian_replaced'] = $true
        $provenance['base_guardian_sha256'] = $envelope.windows_guardian_sha256.ToLowerInvariant()
        $provenance['selected_guardian_sha256'] = $guardianHash
        $provenance['guardian_bundle_sha256'] = $GuardianBundleSha256
        $provenance['substitutions'][0] = 'native/windows_guardian from qualified guardian bundle; native/windows_host from exact tested host receipt'
        $provenance['substitutions'] += 'AgentRocko.exe and native/windows_guardian from exact qualified guardian bundle'
    }
    if ($Mode -ceq 'DependencyUpdate') {
        $requestPath = [IO.Path]::GetFullPath($NewBuildRequest)
        $provenance.mode = 'qualified-base-dependency-update'
        $provenance.dependency_rebuild_performed = $true
        $provenance.Remove('base_relocated_evidence_sha256')
        $provenance['base_qualification_evidence_sha256'] = $BaseRelocatedEvidenceSha256
        $provenance['new_request_file_sha256'] = $NewBuildRequestSha256
        $provenance['new_request_sha256'] = $updated.request_sha256
        $provenance['retained_python_required'] = $true
    }
    return @{
        Base = $base; Source = $source; SourceFiles = $sourceFiles; Receipt = $receipt;
        RequestPath = $requestPath; NativeReceipt = $NativeBuildReceipt;
        NativeReceiptHash = $nativeHash;
        NativeReplaced = $nativeReplaced; NativeSource = $nativeRoot; NativeFiles = $nativeFiles;
        NativeRuntimeExe = $runtimeExe; NativeWebViewDll = $webViewDll;
        NativeRuntimeHash = Get-PortableFileHash $runtimeExe;
        NativeWebViewHash = Get-PortableFileHash $webViewDll;
        GuardianReplaced = $guardianReplaced; GuardianSource = $guardianRoot;
        GuardianFiles = $guardianFiles; GuardianRuntimeExe = $guardianExe;
        GuardianRuntimeHash = Get-PortableFileHash $guardianExe;
        Provenance = $provenance
    }
}

# Public source-only entry point deliberately exposes no graph-update switch.
function Read-PortableSourceRefresh {
    [CmdletBinding()]
    param(
        [string]$BaseCandidate, [string]$BaseBuildReceiptSha256,
        [string]$BaseRelocatedEvidence, [string]$BaseRelocatedEvidenceSha256,
        [string]$QualifiedSource, [string]$QualifiedSourceManifest,
        [string]$QualifiedSourceManifestSha256, [string]$SourceQualificationReceipt,
        [string]$SourceQualificationReceiptSha256,
        [string]$NativeBuildReceipt, [string]$NativeBuildReceiptSha256,
        [string]$NativeSourceRoot = '', [string]$NativeRuntimeExe = '', [string]$NativeWebViewDll = '',
        [string]$GuardianBundle = '', [string]$GuardianBundleSha256 = ''
    )
    return Read-PortableQualifiedBaseInputs @PSBoundParameters
}

function Copy-PortableRefreshSource($Refresh, [string]$StageRoot) {
    foreach ($relative in $Refresh.SourceFiles.Keys) {
        if ($relative -in @('pyproject.toml', 'agent-rocko.sh') -or
            $relative -match '^(src/|config/|contracts/|engines/|packaging/)') {
            if ($relative -ceq 'config/product/native-host-build-receipt.json') { continue }
            $target = Join-Path $StageRoot $relative
            New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
            Copy-Item -LiteralPath (Join-Path $Refresh.Source $relative) -Destination $target
            if ((Get-PortableFileHash $target) -cne $Refresh.SourceFiles[$relative]) {
                throw "Frozen source changed while copying: $relative"
            }
        }
    }
    if ($Refresh.NativeReplaced -or $Refresh.GuardianReplaced) {
        $nativeStage = Join-Path $StageRoot 'native'
        New-Item -ItemType Directory -Path $nativeStage -Force | Out-Null
        if ($Refresh.GuardianReplaced) {
            foreach ($relative in $Refresh.GuardianFiles.Keys) {
                $target = Join-Path $StageRoot $relative
                New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
                Copy-Item -LiteralPath (Join-Path $Refresh.GuardianSource $relative) -Destination $target
                if ((Get-PortableFileHash $target) -cne $Refresh.GuardianFiles[$relative]) { throw 'Guardian source changed while copying' }
            }
        } else {
            Copy-Item -LiteralPath (Join-Path $Refresh.Base 'native/windows_guardian') -Destination $nativeStage -Recurse
        }
        foreach ($relative in $Refresh.NativeFiles.Keys) {
            $target = Join-Path $nativeStage ('windows_host/' + $relative)
            New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
            Copy-Item -LiteralPath (Join-Path $Refresh.NativeSource ('native/windows_host/' + $relative)) -Destination $target
            if ((Get-PortableFileHash $target) -cne $Refresh.NativeFiles[$relative]) { throw 'Native host source changed while copying' }
        }
    } else {
        Copy-Item -LiteralPath (Join-Path $Refresh.Base 'native') -Destination $StageRoot -Recurse
    }
    if ((Get-PortableFileHash $Refresh.NativeReceipt) -cne $Refresh.NativeReceiptHash) { throw 'Native receipt changed while copying' }
    Copy-Item -LiteralPath $Refresh.NativeReceipt -Destination (Join-Path $StageRoot 'config/product/native-host-build-receipt.json') -Force
    if ((Get-PortableFileHash (Join-Path $StageRoot 'config/product/native-host-build-receipt.json')) -cne $Refresh.NativeReceiptHash) { throw 'Staged native receipt differs' }
}
