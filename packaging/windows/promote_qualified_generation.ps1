[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$CandidateGeneration,
    [Parameter(Mandatory = $true)]
    [string]$Evidence
)

$ErrorActionPreference = 'Stop'
$repoRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent (Split-Path -Parent $PSScriptRoot)))
$buildPortableRoot = [System.IO.Path]::GetFullPath((Join-Path $repoRoot 'build\portable'))
$candidate = [System.IO.Path]::GetFullPath((Resolve-Path -LiteralPath $CandidateGeneration).Path)
$evidencePath = [System.IO.Path]::GetFullPath($Evidence)
$qualificationRoot = [System.IO.Path]::GetFullPath((Join-Path $repoRoot 'docs\qualification'))
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$rollbackRoot = [System.IO.Path]::GetFullPath(
    (Join-Path $buildPortableRoot "visible-envelope-pre-native-guardian-$stamp")
)

if (-not $candidate.StartsWith($buildPortableRoot + [System.IO.Path]::DirectorySeparatorChar)) {
    throw "Candidate must be a retained generation directly under build/portable: $candidate"
}
if (-not $evidencePath.StartsWith($qualificationRoot + [System.IO.Path]::DirectorySeparatorChar)) {
    throw "Promotion evidence must remain under docs/qualification: $evidencePath"
}
if (Test-Path -LiteralPath $evidencePath) {
    throw "Promotion evidence path must be fresh: $evidencePath"
}
if (Test-Path -LiteralPath $rollbackRoot) {
    throw "Rollback root must be fresh: $rollbackRoot"
}

function Get-Identity([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return $null
    }
    return [ordered]@{
        bytes = (Get-Item -LiteralPath $Path).Length
        sha256 = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    }
}

function Assert-File([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Required qualified-generation file is missing: $Path"
    }
    if ((Get-Item -LiteralPath $Path).LinkType -eq 'SymbolicLink') {
        throw "Qualified-generation file must not be a symbolic link: $Path"
    }
}

$required = @(
    'AgentRocko.exe',
    'AgentRockoRuntime.exe',
    'app.json',
    'artifact-manifest.json',
    'linux\rootfs.setup_hash',
    'linux\rootfs.tar.gz',
    'webview.dll',
    'guardian-state\active.guard'
)
foreach ($relativePath in $required) {
    Assert-File (Join-Path $candidate $relativePath)
}

New-Item -ItemType Directory -Path $rollbackRoot | Out-Null
$records = [System.Collections.Generic.List[object]]::new()

function Promote-File([string]$RelativePath) {
    $source = Join-Path $candidate $RelativePath
    $destination = Join-Path $repoRoot $RelativePath
    $destinationParent = Split-Path -Parent $destination
    $backup = Join-Path $rollbackRoot $RelativePath
    $backupParent = Split-Path -Parent $backup
    New-Item -ItemType Directory -Path $destinationParent -Force | Out-Null
    New-Item -ItemType Directory -Path $backupParent -Force | Out-Null
    $temporary = Join-Path $destinationParent ".$(Split-Path -Leaf $destination).promote-$stamp"
    if (Test-Path -LiteralPath $temporary) {
        throw "Promotion temporary path unexpectedly exists: $temporary"
    }
    $prior = Get-Identity $destination
    New-Item -ItemType HardLink -Path $temporary -Target $source | Out-Null
    $expected = Get-Identity $source
    $temporaryIdentity = Get-Identity $temporary
    if ($temporaryIdentity.sha256 -ne $expected.sha256 -or $temporaryIdentity.bytes -ne $expected.bytes) {
        throw "Promotion hard link identity mismatch: $RelativePath"
    }
    if ($null -ne $prior) {
        [System.IO.File]::Replace($temporary, $destination, $backup, $true)
        $retained = Get-Identity $backup
        if ($retained.sha256 -ne $prior.sha256 -or $retained.bytes -ne $prior.bytes) {
            throw "Retained rollback identity mismatch: $RelativePath"
        }
    }
    else {
        [System.IO.File]::Move($temporary, $destination)
    }
    $promoted = Get-Identity $destination
    if ($promoted.sha256 -ne $expected.sha256 -or $promoted.bytes -ne $expected.bytes) {
        throw "Promoted visible identity mismatch: $RelativePath"
    }
    $records.Add([ordered]@{
            path = $RelativePath.Replace('\', '/')
            prior = $prior
            promoted = $promoted
            rollback_path = if ($null -ne $prior) { $backup } else { $null }
            atomic_switch = $true
            materialization = 'hard-link'
        })
}

# The replaceable envelope is made coherent before the survival boundary is exposed.
foreach ($relativePath in @(
        'AgentRockoRuntime.exe',
        'app.json',
        'artifact-manifest.json',
        'linux\rootfs.setup_hash',
        'linux\rootfs.tar.gz',
        'webview.dll'
    )) {
    Promote-File $relativePath
}

$sourceState = Join-Path $candidate 'guardian-state'
$visibleState = Join-Path $repoRoot 'guardian-state'
$temporaryState = Join-Path $repoRoot "guardian-state.promote-$stamp"
$rollbackState = Join-Path $rollbackRoot 'guardian-state'
if (Test-Path -LiteralPath $temporaryState) {
    throw "Guardian-state promotion path unexpectedly exists: $temporaryState"
}
Copy-Item -LiteralPath $sourceState -Destination $temporaryState -Recurse
Assert-File (Join-Path $temporaryState 'active.guard')
if (Test-Path -LiteralPath $visibleState) {
    Move-Item -LiteralPath $visibleState -Destination $rollbackState
}
Move-Item -LiteralPath $temporaryState -Destination $visibleState
$candidateActive = Get-Identity (Join-Path $sourceState 'active.guard')
$visibleActive = Get-Identity (Join-Path $visibleState 'active.guard')
if ($visibleActive.sha256 -ne $candidateActive.sha256 -or $visibleActive.bytes -ne $candidateActive.bytes) {
    throw 'Promoted native guardian state differs from the qualified generation'
}

# The stable native guardian is switched last, after its complete active envelope exists.
Promote-File 'AgentRocko.exe'

$record = [ordered]@{
    schema_version = '1.0.0'
    qualification = 'qualified-portable-generation-visible-promotion'
    status = 'passed'
    promoted_at = (Get-Date).ToUniversalTime().ToString('o')
    candidate_generation = $candidate
    rollback_root = $rollbackRoot
    stable_guardian_switched_last = $true
    guardian_state = [ordered]@{
        candidate_active = $candidateActive
        visible_active = $visibleActive
        prior_state_retained = (Test-Path -LiteralPath $rollbackState)
    }
    files = $records
    side_effect_boundaries = [ordered]@{
        ui_started = $false
        runtime_started = $false
        listener_started = $false
        wsl_distro_started = $false
        gpu_used = $false
        local_model_loaded = $false
        venv_created = $false
        second_python_created = $false
    }
}
$payload = $record | ConvertTo-Json -Depth 8
$evidenceParent = Split-Path -Parent $evidencePath
New-Item -ItemType Directory -Path $evidenceParent -Force | Out-Null
$temporaryEvidence = Join-Path $evidenceParent ".$(Split-Path -Leaf $evidencePath).$stamp.tmp"
[System.IO.File]::WriteAllText($temporaryEvidence, $payload + [Environment]::NewLine)
[System.IO.File]::Move($temporaryEvidence, $evidencePath)
Write-Output $payload
