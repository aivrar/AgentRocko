[CmdletBinding()]
param(
    [ValidateSet('Prepare', 'Apply', 'Recover')][string]$Action = 'Prepare',
    [string]$InstallRoot = '',
    [string]$SourceRoot = '',
    [string]$Bundle = '',
    [string]$ManifestSha256 = ''
)
# Small application update only: no image build/export, pip, models or installs.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $InstallRoot) { $InstallRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$root = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $InstallRoot).Path)
if (-not $SourceRoot) { $SourceRoot = $root }
$source = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $SourceRoot).Path)
function Assert-PlainPath([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            if ((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'Application update paths cannot traverse links or junctions.'
            }
        }
        $cursor = [IO.Path]::GetDirectoryName($cursor)
    }
}
Assert-PlainPath $root
Assert-PlainPath $source
# The Linux name belongs to this installation (guardian-state/wsl-distro.guard, else app.json), as the guardian and
# the storage scripts read it. A copy or a shipped release does not use the app.json name.
function Assert-Plain([string]$Path) { Assert-PlainPath $Path }
. (Join-Path $PSScriptRoot 'model_storage_instance.ps1')
$app = [pscustomobject]@{distro=(Get-ModelStorageDistro $root)}
if ($app.distro -cnotmatch '^linbox-Agent_Rocko(?:_[A-Za-z0-9][A-Za-z0-9_-]{0,47})?$') { throw 'Unexpected application distro.' }
$registered = @(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' |
    Get-ItemProperty | Where-Object DistributionName -CEQ $app.distro)
if ($registered.Count -ne 1) { throw 'AR distro registration is missing or ambiguous.' }
$distroPath = [IO.Path]::GetFullPath($registered[0].BasePath.Replace('\\?\', '')).TrimEnd('\')
$generations = Join-Path $root 'guardian-state\wsl-generations'
if ($distroPath -ine $root -and -not (
    [IO.Path]::GetDirectoryName($distroPath) -ieq $generations -and
    [IO.Path]::GetFileName($distroPath) -cmatch '^(generation|recovery)-[0-9]+$')) {
    throw 'The registered distro belongs to another portable installation.'
}
Assert-PlainPath $distroPath
if ($Bundle -and $Bundle -cnotmatch '^/var/lib/agent-rocko/application-updates/bundles/[A-Za-z0-9_-]{1,96}$') {
    throw 'Use a bounded application-update bundle location.'
}
if (-not $Bundle -and $Action -eq 'Prepare') {
    $Bundle = '/var/lib/agent-rocko/application-updates/bundles/source-' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss-fffffff')
}
if ($Action -eq 'Apply' -and ($ManifestSha256 -cnotmatch '^[0-9a-f]{64}$' -or -not $Bundle)) {
    throw 'Apply requires the prepared bundle and exact manifest hash.'
}
function Assert-NoPendingReplacement {
    foreach ($relative in @('guardian-state/pending.guard', 'guardian-state/wsl-replacement/pending.guard', 'guardian-state/safe-mode.guard')) {
        $path = Join-Path $root $relative
        Assert-PlainPath $path
        if (Test-Path -LiteralPath $path) { throw 'Complete runtime replacement/recovery before updating application source.' }
    }
}
Assert-NoPendingReplacement
$lock = $null
try {
    $lockPath = Join-Path $root 'guardian-state\instance.lock'
    Assert-PlainPath $lockPath
    $lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    Assert-NoPendingReplacement
    $guardian = Join-Path $root 'AgentRocko.exe'
    Assert-PlainPath $guardian
    $guardianText = (& $guardian --guardian-status | Out-String) -join ''
    if ($LASTEXITCODE -ne 0) { throw 'Cannot establish guardian state before source update.' }
    $guardianStatus = $guardianText | ConvertFrom-Json
    if ($guardianStatus.guardian_id -cne 'agent-rocko.windows-guardian/1' -or
        $guardianStatus.pending_replacement -ne $false -or $guardianStatus.recovery_required -ne $false -or
        $guardianStatus.safe_mode -ne $false -or $guardianStatus.active_build_id -cnotmatch '^build-[0-9a-f]{64}$') {
        throw 'Complete runtime replacement/recovery before updating application source.'
    }
    $installedBuild = ((& wsl.exe -d $app.distro -u root --exec /usr/bin/head -c 257 /etc/agent-rocko-build-id) -join '').Trim()
    if ($LASTEXITCODE -ne 0 -or $installedBuild -cne $guardianStatus.active_build_id) {
        throw 'Guardian and Linux runtime differ; complete runtime replacement before updating source.'
    }
    $savedOutputEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $linuxSource = (& wsl.exe -d $app.distro -u root --exec wslpath -a $source)
        $wslPathCode = $LASTEXITCODE
    } finally {
        [Console]::OutputEncoding = $savedOutputEncoding
    }
    if ($wslPathCode -ne 0) { throw 'Could not resolve source inside AR Linux.' }
    $linuxSource = ($linuxSource -join '').Trim()
    $arguments = @('-d', $app.distro, '-u', 'root', '--exec', '/usr/local/bin/python3.14', '-I', '-B',
        "$linuxSource/packaging/linux/update_application_source.py", $Action.ToLowerInvariant())
    if ($Action -eq 'Prepare') { $arguments += @('--source', $linuxSource, '--bundle', $Bundle) }
    if ($Action -eq 'Apply') { $arguments += @('--bundle', $Bundle, '--manifest-sha256', $ManifestSha256) }
    & wsl.exe @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Application source update failed; see the specific refusal above.' }
    if ($Action -eq 'Prepare') { Write-Output "Prepared bundle: $Bundle" }
} finally {
    if ($lock) { $lock.Dispose() }
}
