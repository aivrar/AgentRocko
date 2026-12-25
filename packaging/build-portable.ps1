[CmdletBinding()]
param(
    [switch]$StageOnly,
    [switch]$KeepBuildDistro,
    # Baby step 8, step 5: use the existing build\windows-host when its receipt proves today's native/windows_host
    # sources (Assert-NativeBuildIdentity below); refused otherwise. No cmake, no download, no ctest.
    [switch]$ReuseNativeHost,
    [string[]]$PythonGroups = @(),
    [string]$RootfsBuildRequest = '',
    [string]$RootfsBuildRequestFileSha256 = '',
    [hashtable]$SourceRefresh = $null,
    [hashtable]$DependencyUpdate = $null,
    # The Ubuntu base archive (ubuntu-base.tar.gz) for a full build. No default location: -BaseRootfs, else the
    # AR_BASE_ROOTFS environment variable. A source refresh or dependency update takes its base from its inputs.
    [string]$BaseRootfs = ''
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$buildTemp = Join-Path $repoRoot 'build\temp'
New-Item -ItemType Directory -Force -Path $buildTemp | Out-Null
$env:TEMP = $buildTemp
$env:TMP = $buildTemp
. (Join-Path $PSScriptRoot 'windows/native_source_identity.ps1')
. (Join-Path $PSScriptRoot 'windows/portable_source_refresh.ps1')
. (Join-Path $PSScriptRoot 'windows/portable_dependency_update.ps1')
$refresh = $null
$dependencyUpdateMode = $null -ne $DependencyUpdate
if ($null -ne $SourceRefresh -and $dependencyUpdateMode) { throw 'SourceRefresh and DependencyUpdate are mutually exclusive' }
$qualifiedInputs = if ($dependencyUpdateMode) { $DependencyUpdate } else { $SourceRefresh }
$derivationPrefix = if ($dependencyUpdateMode) { 'dependency-update' } else { 'source-refresh' }
if ($null -ne $qualifiedInputs) {
    if ($StageOnly -or $KeepBuildDistro -or $ReuseNativeHost -or $PythonGroups.Count -or $RootfsBuildRequest -or $RootfsBuildRequestFileSha256 -or $BaseRootfs) {
        throw 'Qualified-base modes cannot override their bound inputs or retain the temporary distro'
    }
    $refresh = if ($dependencyUpdateMode) { Read-PortableDependencyUpdate @DependencyUpdate } else { Read-PortableSourceRefresh @SourceRefresh }
    foreach ($relative in @('packaging/build-portable.ps1', 'packaging/refresh-portable-source.ps1',
        'packaging/windows/native_source_identity.ps1', 'packaging/windows/portable_source_refresh.ps1',
        'packaging/windows/portable_dependency_update.ps1')) {
        if (-not $refresh.SourceFiles.ContainsKey($relative) -or
            (Get-PortableFileHash (Join-Path $repoRoot $relative)) -cne $refresh.SourceFiles[$relative]) {
            throw "Executing refresh builder differs from the qualified source: $relative"
        }
    }
    $RootfsBuildRequest = $refresh.RequestPath
    $RootfsBuildRequestFileSha256 = if ($dependencyUpdateMode) { $DependencyUpdate.RootfsBuildRequestFileSha256 } else { $refresh.Receipt.immutable_request_sha256 }
}
function Resolve-BaseRootfs([string]$Named, [string]$FromEnvironment) {
    $path = if (-not [string]::IsNullOrWhiteSpace($Named)) { $Named } else { $FromEnvironment }
    if ([string]::IsNullOrWhiteSpace($path)) {
        throw 'The Ubuntu base archive is not named. Pass -BaseRootfs <path to ubuntu-base.tar.gz> or set the AR_BASE_ROOTFS environment variable.'
    }
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "The Ubuntu base archive was not found: $path (from $(if (-not [string]::IsNullOrWhiteSpace($Named)) { '-BaseRootfs' } else { 'AR_BASE_ROOTFS' })). Name an existing ubuntu-base.tar.gz file."
    }
    return (Resolve-Path -LiteralPath $path).ProviderPath
}
$nativeHostBuild = Join-Path $repoRoot 'build\windows-host'
$hostExe = Join-Path $nativeHostBuild 'Release\AgentRockoRuntime.exe'
$webViewDll = Join-Path $nativeHostBuild '_deps\webview-build\core\Release\webview.dll'
$guardianManifest = Join-Path $repoRoot 'native\windows_guardian\Cargo.toml'
$guardianLock = Join-Path $repoRoot 'native\windows_guardian\Cargo.lock'
# Pin Cargo's target directory to this installation unless CARGO_TARGET_DIR is set.
$guardianTargetDir = if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) {
    if ([System.IO.Path]::IsPathRooted($env:CARGO_TARGET_DIR)) { $env:CARGO_TARGET_DIR } else { Join-Path (Get-Location).ProviderPath $env:CARGO_TARGET_DIR }
} else { Join-Path $repoRoot 'native\windows_guardian\target' }
# PowerShell names are case-insensitive: a local $baseRootfs would overwrite the -BaseRootfs parameter.
$resolvedBaseRootfs = $null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$outputRoot = Join-Path $repoRoot 'build\portable'
$stageRoot = Join-Path $outputRoot "AgentRocko-0.1.0-$stamp"
$workRoot = Join-Path $repoRoot 'build\portable-work'
$importRoot = Join-Path $workRoot "wsl-$PID-$stamp"
$buildDistro = "linbox-Agent_Rocko-build-$PID-$stamp"
$normalizedPythonGroups = @()
$rootfsBuildRequestValue = $null
$rootfsBuildRequestPath = $null
$nativeBuildReceipt = Join-Path $nativeHostBuild 'native-host-build.json'
if ($null -ne $refresh) {
    $resolvedBaseRootfs = Join-Path $refresh.Base 'linux/rootfs.tar.gz'
    $hostExe = $refresh.NativeRuntimeExe
    $webViewDll = $refresh.NativeWebViewDll
    $guardianExe = $refresh.GuardianRuntimeExe
    $nativeBuildReceipt = $refresh.NativeReceipt
}
if ($null -eq $refresh) { $resolvedBaseRootfs = Resolve-BaseRootfs $BaseRootfs $env:AR_BASE_ROOTFS }

if ([string]::IsNullOrWhiteSpace($RootfsBuildRequest) -ne [string]::IsNullOrWhiteSpace($RootfsBuildRequestFileSha256)) {
    throw "RootfsBuildRequest and RootfsBuildRequestFileSha256 must be supplied together"
}
if (-not [string]::IsNullOrWhiteSpace($RootfsBuildRequest)) {
    if ($StageOnly) {
        throw "RootfsBuildRequest requires a complete portable rootfs build"
    }
    if ($PSBoundParameters.ContainsKey('PythonGroups') -and $PythonGroups.Count -gt 0) {
        throw "PythonGroups cannot override an exact RootfsBuildRequest"
    }
    if ($RootfsBuildRequestFileSha256 -cnotmatch '^[0-9a-f]{64}$') {
        throw "RootfsBuildRequestFileSha256 must be lowercase SHA-256"
    }
    $rootfsBuildRequestPath = [System.IO.Path]::GetFullPath($RootfsBuildRequest)
    if (-not (Test-Path -LiteralPath $rootfsBuildRequestPath -PathType Leaf)) {
        throw "RootfsBuildRequest is unavailable"
    }
    $requestItem = Get-Item -LiteralPath $rootfsBuildRequestPath -Force
    if (($requestItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "RootfsBuildRequest cannot be a link or reparse point"
    }
    if ($requestItem.Length -lt 1 -or $requestItem.Length -gt 1MB) {
        throw "RootfsBuildRequest exceeds its byte bound"
    }
    $observedRequestFileHash = (Get-FileHash -LiteralPath $rootfsBuildRequestPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($observedRequestFileHash -cne $RootfsBuildRequestFileSha256) {
        throw "RootfsBuildRequest bytes differ from the approved handoff"
    }
    $rootfsBuildRequestValue = Get-Content -LiteralPath $rootfsBuildRequestPath -Raw -Encoding utf8 | ConvertFrom-Json
    $expectedRequestFields = @(
        'accepts_command_text',
        'builder_entrypoint',
        'builder_id',
        'component_request',
        'component_request_sha256',
        'exact_lock_hashes',
        'expected_active_build_id',
        'immutable_graph_receipt_path',
        'immutable_request_path',
        'live_python_mutation',
        'portable_envelope_built',
        'promotion_performed',
        'request_id',
        'request_sha256',
        'schema_version',
        'shared_python_group_ids',
        'shared_python_plan_digest',
        'stage_only',
        'virtual_environment_created'
    ) | Sort-Object
    $actualRequestFields = @($rootfsBuildRequestValue.PSObject.Properties.Name | Sort-Object)
    if (Compare-Object -ReferenceObject $expectedRequestFields -DifferenceObject $actualRequestFields) {
        throw "RootfsBuildRequest has an invalid shape"
    }
    if (
        $rootfsBuildRequestValue.schema_version -ne 1 -or
        $rootfsBuildRequestValue.builder_id -cne 'agent-rocko.portable-rootfs-builder/1' -or
        $rootfsBuildRequestValue.builder_entrypoint -cne 'packaging/build-portable.ps1' -or
        $rootfsBuildRequestValue.stage_only -ne $false -or
        $rootfsBuildRequestValue.accepts_command_text -ne $false -or
        $rootfsBuildRequestValue.live_python_mutation -ne $false -or
        $rootfsBuildRequestValue.virtual_environment_created -ne $false -or
        $rootfsBuildRequestValue.portable_envelope_built -ne $false -or
        $rootfsBuildRequestValue.promotion_performed -ne $false
    ) {
        throw "RootfsBuildRequest does not name the fixed no-live-mutation builder contract"
    }
    $PythonGroups = @($rootfsBuildRequestValue.shared_python_group_ids)
    $approvedLocks = @($rootfsBuildRequestValue.exact_lock_hashes)
    if ($approvedLocks.Count -lt 1 -or $approvedLocks.Count -gt 128) {
        throw "RootfsBuildRequest exact locks are outside their bound"
    }
    foreach ($lock in $approvedLocks) {
        if (
            [string]::IsNullOrWhiteSpace($lock.owner_id) -or
            [string]::IsNullOrWhiteSpace($lock.relative_path) -or
            $lock.relative_path.Contains('\') -or
            $lock.relative_path.StartsWith('/') -or
            $lock.relative_path.Split('/') -contains '..' -or
            $lock.sha256 -cnotmatch '^[0-9a-f]{64}$'
        ) {
            throw "RootfsBuildRequest contains an invalid exact lock"
        }
        $inputSource = if ($null -eq $refresh) { $repoRoot } else { $refresh.Source }
        $lockPath = [System.IO.Path]::GetFullPath((Join-Path $inputSource $lock.relative_path.Replace('/', '\')))
        $resolvedRepo = [System.IO.Path]::GetFullPath($inputSource)
        if (-not $lockPath.StartsWith($resolvedRepo + [System.IO.Path]::DirectorySeparatorChar)) {
            throw "RootfsBuildRequest exact lock escaped the repository"
        }
        if (-not (Test-Path -LiteralPath $lockPath -PathType Leaf)) {
            throw "RootfsBuildRequest exact lock is unavailable"
        }
        $lockItem = Get-Item -LiteralPath $lockPath -Force
        if (($lockItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "RootfsBuildRequest exact lock cannot be a reparse point"
        }
        $lockHash = (Get-FileHash -LiteralPath $lockPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($lockHash -cne $lock.sha256) {
            throw "RootfsBuildRequest exact lock changed: $($lock.owner_id)"
        }
    }
}

if ($PythonGroups.Count -gt 32) {
    throw "PythonGroups cannot contain more than 32 entries"
}
foreach ($groupId in $PythonGroups) {
    if (
        [string]::IsNullOrWhiteSpace($groupId) -or
        $groupId.Length -gt 128 -or
        $groupId -cnotmatch '^python\.[a-z0-9]+(?:[._-][a-z0-9]+)*$'
    ) {
        throw "PythonGroups contains an invalid shared Python group identifier"
    }
    if ($normalizedPythonGroups -ccontains $groupId) {
        throw "PythonGroups contains a duplicate shared Python group identifier"
    }
    $normalizedPythonGroups += $groupId
}
$normalizedPythonGroups = @($normalizedPythonGroups | Sort-Object)
$pythonGroupValue = [string]::Join(',', $normalizedPythonGroups)

if ($StageOnly -and $normalizedPythonGroups.Count -gt 0) {
    throw "StageOnly cannot activate shared Python groups without building a rootfs"
}

function Assert-File([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Required build input not found: $Path"
    }
}

function Assert-UnderBuild([string]$Path) {
    $resolvedBuild = [System.IO.Path]::GetFullPath((Join-Path $repoRoot 'build'))
    $resolvedPath = [System.IO.Path]::GetFullPath($Path)
    if (-not $resolvedPath.StartsWith($resolvedBuild + [System.IO.Path]::DirectorySeparatorChar)) {
        throw "Refusing build operation outside the repository build directory: $resolvedPath"
    }
}

function Copy-Tree([string]$RelativePath) {
    $source = Join-Path $repoRoot $RelativePath
    $destination = Join-Path $stageRoot $RelativePath
    $destinationParent = Split-Path -Parent $destination
    New-Item -ItemType Directory -Path $destinationParent -Force | Out-Null
    Copy-Item -LiteralPath $source -Destination $destination -Recurse -Force
}

function Get-Djb2([string]$Value) {
    [uint64]$hash = 5381
    foreach ($byte in [System.Text.Encoding]::UTF8.GetBytes($Value)) {
        $hash = (([uint64]$hash * [uint64]33) + [uint64]$byte) % [uint64]4294967296
    }
    return ([uint32]$hash).ToString('x')
}

if ($null -eq $refresh) {
    if ($ReuseNativeHost) {
        Write-Host 'Native host: not rebuilt (-ReuseNativeHost); the existing build\windows-host is checked against its receipt.'
    } else {
        & (Join-Path $PSScriptRoot 'windows\build_native_host.ps1')
    }
}
Assert-File $hostExe
Assert-File $webViewDll
Assert-File $resolvedBaseRootfs
Assert-File $guardianManifest
Assert-File $guardianLock
Assert-UnderBuild $stageRoot
Assert-UnderBuild $importRoot

if ($null -eq $refresh) {
    $previousOutputEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
        $guardianBuildOutput = & cargo.exe build --release --locked --manifest-path $guardianManifest --target-dir $guardianTargetDir --message-format=json-render-diagnostics
        if ($LASTEXITCODE -ne 0) {
            throw "Agent Rocko native Windows guardian build failed with exit code $LASTEXITCODE"
        }
    } finally {
        [Console]::OutputEncoding = $previousOutputEncoding
    }
    $guardianExecutables = @($guardianBuildOutput | ForEach-Object {
        $artifact = $_ | ConvertFrom-Json
        if ($artifact.reason -eq 'compiler-artifact' -and $artifact.target.name -eq 'agent-rocko-guardian' -and
            $artifact.target.kind -contains 'bin' -and -not [string]::IsNullOrWhiteSpace($artifact.executable)) {
            $artifact.executable
        }
    })
    if ($guardianExecutables.Count -ne 1) {
        throw "Expected one guardian executable from Cargo, found $($guardianExecutables.Count)"
    }
    $guardianExe = $guardianExecutables[0]
}
Assert-File $guardianExe
$nativeSourceRoot = if ($null -eq $refresh) { $repoRoot } else { $refresh.NativeSource }
try {
    $nativeReceiptHash = Assert-NativeBuildIdentity $nativeBuildReceipt $nativeSourceRoot $hostExe $webViewDll
} catch {
    if ($ReuseNativeHost) {
        throw "Refusing -ReuseNativeHost: the existing native host build does not match today's sources ($($_.Exception.Message)); build without -ReuseNativeHost."
    }
    throw
}
if ($ReuseNativeHost) {
    Write-Host 'Native host: reused; its receipt matches today''s native/windows_host sources, AgentRockoRuntime.exe and webview.dll.'
}

New-Item -ItemType Directory -Path $stageRoot -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $stageRoot 'linux') -Force | Out-Null

if ($null -ne $rootfsBuildRequestValue) {
    Copy-Item -LiteralPath $rootfsBuildRequestPath -Destination (Join-Path $stageRoot 'rootfs-component-build-request.json')
}

Copy-Item -LiteralPath $guardianExe -Destination (Join-Path $stageRoot 'AgentRocko.exe')
if ($null -ne $refresh -and (Get-PortableFileHash (Join-Path $stageRoot 'AgentRocko.exe')) -cne $refresh.GuardianRuntimeHash) {
    throw 'Qualified guardian changed while copying'
}
Copy-Item -LiteralPath $hostExe -Destination (Join-Path $stageRoot 'AgentRockoRuntime.exe')
Copy-Item -LiteralPath $webViewDll -Destination (Join-Path $stageRoot 'webview.dll')
if ($null -ne $refresh -and (
    (Get-PortableFileHash (Join-Path $stageRoot 'AgentRockoRuntime.exe')) -cne $refresh.NativeRuntimeHash -or
    (Get-PortableFileHash (Join-Path $stageRoot 'webview.dll')) -cne $refresh.NativeWebViewHash)) {
    throw 'Selected native host binaries changed while copying to the portable envelope'
}
if ($null -eq $refresh) {
    Copy-Item -LiteralPath (Join-Path $repoRoot 'packaging\linbox\app.json') -Destination (Join-Path $stageRoot 'app.json')
} else {
    Copy-Item -LiteralPath (Join-Path $refresh.Base 'app.json') -Destination (Join-Path $stageRoot 'app.json')
}

if ($null -eq $refresh) {
foreach ($relativePath in @(
    'agent-rocko.sh',
    'pyproject.toml',
    'src',
    'config\product',
    'contracts\foundation',
    'contracts\product',
    'contracts\spine',
    'engines',
    'packaging\linux',
    'packaging\windows',
    'packaging\linbox',
    'packaging\build-portable.ps1',
    'packaging\refresh-portable-source.ps1',
    'packaging\publish_first_use_qualification.py',
    'packaging\portable_inventory.py',
    'native\windows_guardian\Cargo.toml',
    'native\windows_guardian\Cargo.lock',
    'native\windows_guardian\build.rs',
    'native\windows_guardian\resources',
    'native\windows_guardian\src',
    'native\windows_host'
)) {
    Copy-Tree $relativePath
}
} else {
    Copy-PortableRefreshSource $refresh $stageRoot
    # setup needs the real parent envelope while creating the new image; the
    # newly exported envelope replaces this input only after export completes.
    Copy-Item -LiteralPath (Join-Path $refresh.Base 'artifact-manifest.json') -Destination (Join-Path $stageRoot 'artifact-manifest.json')
}
foreach ($noticeFile in @('LICENSE', 'THIRD_PARTY_NOTICES.md')) {
    $noticeSource = Join-Path $repoRoot $noticeFile
    if (-not (Test-Path -LiteralPath $noticeSource -PathType Leaf)) {
        throw "Required license/notice file missing from repository root: $noticeFile"
    }
    Copy-Item -LiteralPath $noticeSource -Destination (Join-Path $stageRoot $noticeFile) -Force
}
# Per-copy identity is deliberately outside the qualified application envelope.
$instanceSource = if ($null -eq $refresh) { Join-Path $repoRoot 'packaging/linbox/instance.ini' } else { Join-Path $refresh.Base 'instance.ini' }
if (Test-Path -LiteralPath $instanceSource) {
    Copy-Item -LiteralPath $instanceSource -Destination (Join-Path $stageRoot 'instance.ini')
}
Copy-Item -LiteralPath (Join-Path $repoRoot 'packaging/linbox/Create another copy.cmd') -Destination $stageRoot
Copy-Item -LiteralPath $nativeBuildReceipt -Destination (Join-Path $stageRoot 'config/product/native-host-build-receipt.json') -Force
$null = Assert-NativeBuildIdentity (Join-Path $stageRoot 'config/product/native-host-build-receipt.json') $stageRoot (Join-Path $stageRoot 'AgentRockoRuntime.exe') (Join-Path $stageRoot 'webview.dll')

# Source qualification may leave ignored bytecode beside reviewed engine code.
# A fresh distro must compile its own bytecode for its installed Python.
$bytecodeDirectories = @(
    Get-ChildItem -LiteralPath $stageRoot -Recurse -Force -Directory -Filter '__pycache__'
) | Sort-Object -Property FullName -Descending
foreach ($directory in $bytecodeDirectories) {
    Assert-UnderBuild $directory.FullName
    Remove-Item -LiteralPath $directory.FullName -Recurse -Force
}
$bytecodeFiles = @(
    Get-ChildItem -LiteralPath $stageRoot -Recurse -Force -File |
        Where-Object { $_.Extension -in @('.pyc', '.pyo') }
)
foreach ($file in $bytecodeFiles) {
    Assert-UnderBuild $file.FullName
    Remove-Item -LiteralPath $file.FullName -Force
}

foreach ($requiredStageFile in @(
    (Join-Path $stageRoot 'AgentRocko.exe'),
    (Join-Path $stageRoot 'AgentRockoRuntime.exe'),
    (Join-Path $stageRoot 'app.json'),
    (Join-Path $stageRoot 'agent-rocko.sh'),
    (Join-Path $stageRoot 'pyproject.toml'),
    (Join-Path $stageRoot 'src\agent_rocko\__init__.py'),
    (Join-Path $stageRoot 'packaging\linux\container_entry.sh'),
    (Join-Path $stageRoot 'packaging\linux\setup.sh')
)) {
    Assert-File $requiredStageFile
}

if ($StageOnly) {
    Write-Output "Staged portable Agent Rocko package: $stageRoot"
    exit 0
}

if ($null -ne $refresh) {
    $merged = @(Get-ChildItem -LiteralPath $stageRoot -File -Recurse | ForEach-Object {
        $relative = $_.FullName.Substring($stageRoot.Length + 1).Replace('\', '/')
        if (($relative -eq 'pyproject.toml' -or $relative -match '^(src/|config/|contracts/|engines/|packaging/|native/)') -and
            $relative -notmatch '^src/[^/]+\.egg-info/') {
            [ordered]@{path = $relative; sha256 = (Get-PortableFileHash $_.FullName)}
        }
    } | Sort-Object { $_.path })
    $utf8 = New-Object System.Text.UTF8Encoding -ArgumentList $false
    $mergedPath = Join-Path $stageRoot "$derivationPrefix-manifest.json"
    [IO.File]::WriteAllText($mergedPath, (ConvertTo-Json -InputObject $merged -Depth 4), $utf8)
    $refresh.Provenance['merged_source_manifest_sha256'] = Get-PortableFileHash $mergedPath
    [IO.File]::WriteAllText((Join-Path $stageRoot "$derivationPrefix-provenance.json"),
        ($refresh.Provenance | ConvertTo-Json -Depth 5), $utf8)
    Copy-Item -LiteralPath $qualifiedInputs.QualifiedSourceManifest -Destination (Join-Path $stageRoot "$derivationPrefix-input-manifest.json")
    Copy-Item -LiteralPath $qualifiedInputs.SourceQualificationReceipt -Destination (Join-Path $stageRoot "$derivationPrefix-qualification.json")
    Copy-Item -LiteralPath (Join-Path $refresh.Base 'rootfs-component-build-receipt.json') -Destination (Join-Path $stageRoot "$derivationPrefix-base-receipt.json")
    if ($dependencyUpdateMode) {
        Copy-Item -LiteralPath $DependencyUpdate.BaseQualificationEvidence -Destination (Join-Path $stageRoot 'dependency-update-base-qualification.json')
    }
}

$hostLogicalProcessors = [int][Environment]::ProcessorCount
if ($hostLogicalProcessors -lt 1) {
    throw "Could not resolve the available host logical processor count"
}
$halfHostLogicalProcessors = [int][Math]::Floor($hostLogicalProcessors / 2.0)
$setupCpuCount = [Math]::Max(2, $halfHostLogicalProcessors)
$setupCpuCount = [Math]::Min(8, $setupCpuCount)
$setupCpuCount = [int][Math]::Min($hostLogicalProcessors, $setupCpuCount)
$setupCpuList = if ($setupCpuCount -eq 1) {
    '0'
} else {
    "0-$($setupCpuCount - 1)"
}

$importAttempted = $false
$existingDistros = @(& wsl.exe --list --quiet) -replace "`0", ''
if ($LASTEXITCODE -ne 0 -or @($existingDistros | ForEach-Object { $_.Trim() }) -contains $buildDistro) {
    throw 'Could not prove the temporary build distro is unowned'
}
if (Test-Path -LiteralPath $importRoot) { throw 'Temporary build import directory already exists' }
try {
    New-Item -ItemType Directory -Path $importRoot | Out-Null
    $importRootItem = Get-Item -LiteralPath $importRoot -Force
    if (
        -not $importRootItem.PSIsContainer -or
        ($importRootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    ) {
        throw "Temporary WSL import root must be a real directory"
    }

    $importAttempted = $true
    & wsl.exe --import $buildDistro $importRoot $resolvedBaseRootfs --version 2
    if ($LASTEXITCODE -ne 0) {
        throw "WSL import failed with exit code $LASTEXITCODE"
    }

    $linuxDrive = $stageRoot.Substring(0, 1).ToLowerInvariant()
    $linuxTail = $stageRoot.Substring(2).Replace('\', '/')
    $linuxStage = "/mnt/$linuxDrive$linuxTail"
    if (-not $linuxStage.StartsWith('/mnt/')) {
        throw "Could not resolve the staged package inside the build distro"
    }

    $setupArguments = @(
        '--distribution',
        $buildDistro,
        '--user',
        'root',
        '--cd',
        '/',
        '--',
        'taskset',
        '--cpu-list',
        $setupCpuList,
        'env',
        '-u',
        'PYTHONPATH',
        "AR_SOURCE=$linuxStage"
    )
    if ($dependencyUpdateMode) {
        & wsl.exe --distribution $buildDistro --user root --cd / -- /usr/local/bin/python3.14 -I -B "$linuxStage/packaging/linux/verify_dependency_update.py" --stage $linuxStage --phase before
        if ($LASTEXITCODE -ne 0) { throw 'Qualified dependency update preflight failed' }
        $setupArguments += @('AR_IMAGE_BUILD=1', 'AR_REUSE_QUALIFIED_PYTHON=1')
    } elseif ($null -ne $refresh) {
        & wsl.exe --distribution $buildDistro --user root --cd / -- /usr/local/bin/python3.14 -I -B "$linuxStage/packaging/linux/verify_source_refresh.py" --stage $linuxStage --phase before
        if ($LASTEXITCODE -ne 0) { throw 'Source refresh dependency preflight failed' }
        $setupArguments += @('AR_SOURCE_REFRESH=1', 'AR_IMAGE_BUILD=0', 'AR_PYTHON_GROUPS=', 'AR_ROOTFS_COMPONENT_BUILD_REQUEST=')
    } else {
        $setupArguments += 'AR_IMAGE_BUILD=1'
    }
    if ($pythonGroupValue -and ($null -eq $refresh -or $dependencyUpdateMode)) {
        $setupArguments += "AR_PYTHON_GROUPS=$pythonGroupValue"
    }
    if ($null -ne $rootfsBuildRequestValue -and ($null -eq $refresh -or $dependencyUpdateMode)) {
        $setupArguments += "AR_ROOTFS_COMPONENT_BUILD_REQUEST=$linuxStage/rootfs-component-build-request.json"
    }
    $setupArguments += @('bash', "$linuxStage/packaging/linux/setup.sh")
    # Windows PowerShell surfaces native stderr as an error record under Stop.
    # Setup may print warnings; its exit code remains the authoritative result.
    $priorErrorAction = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & wsl.exe @setupArguments
        $setupExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $priorErrorAction
    }
    if ($setupExitCode -ne 0) {
        throw "Agent Rocko Linux setup failed with exit code $setupExitCode"
    }
    if ($dependencyUpdateMode) {
        & wsl.exe --distribution $buildDistro --user root --cd / -- /usr/local/bin/python3.14 -I -B "$linuxStage/packaging/linux/verify_dependency_update.py" --stage $linuxStage --phase after
        if ($LASTEXITCODE -ne 0) { throw 'Qualified dependency update runtime/source verification failed' }
    } elseif ($null -ne $refresh) {
        & wsl.exe --distribution $buildDistro --user root --cd / -- /usr/local/bin/python3.14 -I -B "$linuxStage/packaging/linux/verify_source_refresh.py" --stage $linuxStage --phase after
        if ($LASTEXITCODE -ne 0) { throw 'Source refresh installed/source/dependency verification failed' }
    }

    $verifyInstalledRuntime = "import pathlib, agent_rocko; from agent_rocko.product_registry import load_product_manifest; p=pathlib.Path(agent_rocko.__file__).resolve(); assert pathlib.Path('/usr/local/lib/python3.14/site-packages') in p.parents, p; assert load_product_manifest()['product']['ingress']['port'] == 10190"
    & wsl.exe --distribution $buildDistro --user root --cd / -- env -u PYTHONPATH /usr/local/bin/python3.14 -c $verifyInstalledRuntime
    if ($LASTEXITCODE -ne 0) {
        throw "Installed Agent Rocko runtime verification failed"
    }

    if ($null -ne $rootfsBuildRequestValue) {
        & wsl.exe --distribution $buildDistro --user root --cd / -- cp -- '/usr/local/share/agent-rocko/shared-python-graph-build.json' "$linuxStage/rootfs-component-graph-receipt.json"
        if ($LASTEXITCODE -ne 0) {
            throw "Could not export the immutable shared Python graph receipt"
        }
    }

    & wsl.exe -d $buildDistro -u root -- bash -lc 'rm -f /etc/machine-id /etc/agent-rocko-build-id; rm -rf /tmp/* /var/tmp/* /run/agent-rocko'
    if ($LASTEXITCODE -ne 0) {
        throw "Portable rootfs cleanup failed"
    }

    & wsl.exe --distribution $buildDistro --user root --exec /usr/local/bin/python3.14 -I -B "$linuxStage/packaging/linux/assert_model_free_image.py"
    if ($LASTEXITCODE -ne 0) { throw "Refusing runtime image containing downloaded model storage" }

    & wsl.exe --terminate $buildDistro
    if ($LASTEXITCODE -ne 0) {
        throw "Could not stop the temporary build distro before export"
    }

    & wsl.exe --distribution $buildDistro --user root --exec /bin/sh -c 'find /usr/local/share/agent-rocko/source -type d -exec chmod go-w {} +; find /usr/local/share/agent-rocko/source -type f -exec chmod go-w {} +'
    if ($LASTEXITCODE -ne 0) { throw 'Could not protect the retained application source permissions' }
    & wsl.exe --terminate $buildDistro
    if ($LASTEXITCODE -ne 0) { throw 'Could not stop the build distro before export' }
    $partialRootfs = Join-Path $stageRoot 'linux\rootfs.tar.gz.partial'
    $finalRootfs = Join-Path $stageRoot 'linux\rootfs.tar.gz'
    & wsl.exe --export $buildDistro $partialRootfs
    if ($LASTEXITCODE -ne 0) {
        throw "WSL export failed with exit code $LASTEXITCODE"
    }
    $rootfsItem = Get-Item -LiteralPath $partialRootfs
    if ($rootfsItem.Length -lt 10MB) {
        throw "Exported rootfs is unexpectedly small: $($rootfsItem.Length) bytes"
    }
    Move-Item -LiteralPath $partialRootfs -Destination $finalRootfs

    $setupHash = Get-Djb2 '|bash /opt/app/packaging/linux/setup.sh|'
    Set-Content -LiteralPath (Join-Path $stageRoot 'linux\rootfs.setup_hash') -Value $setupHash -NoNewline -Encoding ascii
    $rootfsHash = (Get-FileHash -LiteralPath $finalRootfs -Algorithm SHA256).Hash
    $rootfsLifecycle = $null
    if ($null -ne $rootfsBuildRequestValue) {
        $graphReceiptPath = Join-Path $stageRoot 'rootfs-component-graph-receipt.json'
        Assert-File $graphReceiptPath
        $graphReceiptHash = (Get-FileHash -LiteralPath $graphReceiptPath -Algorithm SHA256).Hash.ToLowerInvariant()
        $stagedRootfsRequestPath = Join-Path $stageRoot 'rootfs-component-build-request.json'
        Assert-File $stagedRootfsRequestPath
        $stagedRootfsRequestHash = (Get-FileHash -LiteralPath $stagedRootfsRequestPath -Algorithm SHA256).Hash.ToLowerInvariant()
        $rootfsLifecycle = [ordered]@{
            schema_version = 1
            builder_id = 'agent-rocko.portable-rootfs-builder/1'
            build_request_sha256 = $rootfsBuildRequestValue.request_sha256
            component_request_sha256 = $rootfsBuildRequestValue.component_request_sha256
            selected_component_ids = @($rootfsBuildRequestValue.component_request.selected_component_ids)
            resolved_component_ids = @($rootfsBuildRequestValue.component_request.resolved_component_ids)
            shared_python_group_ids = @($rootfsBuildRequestValue.shared_python_group_ids)
            shared_python_plan_digest = $rootfsBuildRequestValue.shared_python_plan_digest
            exact_lock_hashes = @($rootfsBuildRequestValue.exact_lock_hashes)
            immutable_request_path = '/usr/local/share/agent-rocko/rootfs-component-build-request.json'
            immutable_request_sha256 = $stagedRootfsRequestHash
            immutable_graph_receipt_path = '/usr/local/share/agent-rocko/shared-python-graph-build.json'
            immutable_graph_receipt_sha256 = $graphReceiptHash
        }
    }
    $importTailJson = & wsl.exe --distribution $buildDistro --user root --cd / -- /usr/local/bin/python3.14 -I -B "$linuxStage/packaging/linux/record_import_tail.py" "$linuxStage/linux/rootfs.tar.gz"
    if ($LASTEXITCODE -ne 0) { throw 'Could not record the Linux archive completeness evidence' }
    $importTail = ($importTailJson -join "`n") | ConvertFrom-Json
    $artifact = [ordered]@{
        schema_version = '1.0.0'
        product = 'agent-rocko'
        release = '0.1.0'
        created_at = (Get-Date).ToUniversalTime().ToString('o')
        distro = 'linbox-Agent_Rocko'
        ingress = '127.0.0.1:10190'
        python = 'direct-ar-owned-cpython-3.14.7'
        rootfs_sha256 = $rootfsHash
        import_tail = @($importTail)
        donor_runtime_dependencies = @()
        development_directories_included = @()
        build_toolchain_included = $false
        windows_guardian = 'native-rust-std-only-agent-rocko.windows-guardian-1'
        windows_guardian_sha256 = (Get-FileHash -LiteralPath (Join-Path $stageRoot 'AgentRocko.exe') -Algorithm SHA256).Hash
        windows_runtime_host_sha256 = (Get-FileHash -LiteralPath (Join-Path $stageRoot 'AgentRockoRuntime.exe') -Algorithm SHA256).Hash.ToLowerInvariant()
        native_host_build_receipt_sha256 = $nativeReceiptHash
        replaceable_envelope = @(
            'AgentRockoRuntime.exe',
            'app.json',
            'artifact-manifest.json',
            'linux/rootfs.setup_hash',
            'linux/rootfs.tar.gz',
            'webview.dll'
        )
    }
    if ($null -ne $rootfsLifecycle) {
        $artifact['rootfs_component_lifecycle'] = $rootfsLifecycle
    }
    if ($null -ne $refresh) {
        $artifact[$derivationPrefix.Replace('-', '_') + '_provenance_sha256'] = Get-PortableFileHash (Join-Path $stageRoot "$derivationPrefix-provenance.json")
        $artifact[$derivationPrefix.Replace('-', '_')] = $refresh.Provenance
    }
    $artifactJson = $artifact | ConvertTo-Json -Depth 4
    $utf8WithoutBom = New-Object System.Text.UTF8Encoding -ArgumentList $false
    [System.IO.File]::WriteAllText(
        (Join-Path $stageRoot 'artifact-manifest.json'),
        $artifactJson + [Environment]::NewLine,
        $utf8WithoutBom
    )

    if ($null -ne $rootfsBuildRequestValue) {
        $stageRootBase64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($stageRoot))
        & wsl.exe --distribution $buildDistro --user root --cd / -- env -u PYTHONPATH /usr/local/bin/python3.14 "$linuxStage/packaging/linux/create_rootfs_component_build_receipt.py" --build-request "$linuxStage/rootfs-component-build-request.json" --candidate-root "$linuxStage" --receipt-candidate-root-base64 $stageRootBase64 --receipt "$linuxStage/rootfs-component-build-receipt.json" | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "Portable rootfs component build receipt creation failed"
        }
        Assert-File (Join-Path $stageRoot 'rootfs-component-build-receipt.json')
        & wsl.exe --terminate $buildDistro
        if ($LASTEXITCODE -ne 0) {
            throw "Could not stop the receipt-generation build distro"
        }
    }

    $guardianPort = '10190'
    $guardianDistro = 'linbox-Agent_Rocko'
    $instancePath = Join-Path $stageRoot 'instance.ini'
    if (Test-Path -LiteralPath $instancePath) {
        $instance = ConvertFrom-StringData (Get-Content -LiteralPath $instancePath -Raw)
        $guardianPort = [string]$instance.port
        $guardianDistro = [string]$instance.distro
    }
    $guardianBuildId = "build-$($rootfsHash.ToLowerInvariant())"
    $guardianBootstrap = Start-Process -FilePath (Join-Path $stageRoot 'AgentRocko.exe') -ArgumentList @(
        '--guardian-bootstrap',
        $guardianBuildId,
        '--health-port',
        $guardianPort,
        '--health-timeout-ms',
        '300000',
        '--max-restart-attempts',
        '3',
        '--wsl-distro',
        $guardianDistro
    ) -Wait -PassThru -WindowStyle Hidden
    if ($guardianBootstrap.ExitCode -ne 0) {
        throw "Agent Rocko native Windows guardian bootstrap failed with exit code $($guardianBootstrap.ExitCode)"
    }
    Assert-File (Join-Path $stageRoot 'guardian-state\active.guard')

    Write-Output "Portable Agent Rocko package assembled: $stageRoot"
    Write-Output "Rootfs SHA-256: $rootfsHash"
}
finally {
    if (-not $KeepBuildDistro -and $importAttempted) {
        $registeredNames = @(& wsl.exe --list --quiet) -replace "`0", ''
        if ($LASTEXITCODE -ne 0) {
            throw "Could not enumerate WSL distributions during build cleanup"
        }
        $registeredNames = @(
            $registeredNames |
                ForEach-Object { $_.Trim() } |
                Where-Object { $_ }
        )
        if ($registeredNames -contains $buildDistro) {
            & wsl.exe --unregister $buildDistro | Out-Null
            if ($LASTEXITCODE -ne 0) {
                throw "Could not unregister the exact temporary build distro: $buildDistro"
            }
        }
        $remainingNames = @(& wsl.exe --list --quiet) -replace "`0", ''
        if ($LASTEXITCODE -ne 0) {
            throw "Could not verify WSL distributions after build cleanup"
        }
        $remainingNames = @(
            $remainingNames |
                ForEach-Object { $_.Trim() } |
                Where-Object { $_ }
        )
        if ($remainingNames -contains $buildDistro) {
            throw "Exact temporary build distro survived cleanup: $buildDistro"
        }
        Assert-UnderBuild $importRoot
        if (Test-Path -LiteralPath $importRoot) {
            Assert-PortablePlainPath $importRoot
            $importRootItem = Get-Item -LiteralPath $importRoot -Force
            if (
                -not $importRootItem.PSIsContainer -or
                ($importRootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
            ) {
                throw "Refusing to remove an unsafe temporary WSL import root: $importRoot"
            }
            Remove-Item -LiteralPath $importRoot -Recurse -Force
        }
        if (Test-Path -LiteralPath $importRoot) {
            throw "Temporary WSL import root survived cleanup: $importRoot"
        }
    }
}
