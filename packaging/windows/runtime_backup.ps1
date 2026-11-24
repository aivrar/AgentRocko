[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Backup', 'Verify', 'StageRestore')]
    [string]$Action,
    [Parameter(Mandatory = $true)][string]$BackupPath,
    [string]$RestorePath,
    [ValidateSet('tar', 'vhd')][string]$Format = 'tar',
    [string]$InstallRoot = ''
)

# Offline runtime image recovery. Does not unregister a distro, replace active
# files, start WSL, or assume that graph snapshots contain runtime dependencies.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $InstallRoot) { $InstallRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
function ConvertTo-RuntimePath([string]$Path) {
    # WSL registry paths commonly use the extended Windows prefix.
    if ($Path.StartsWith('\\?\UNC\', [StringComparison]::OrdinalIgnoreCase)) {
        $Path = '\\' + $Path.Substring(8)
    } elseif ($Path.StartsWith('\\?\', [StringComparison]::OrdinalIgnoreCase)) {
        $Path = $Path.Substring(4)
    }
    $full = [IO.Path]::GetFullPath($Path)
    if ($full.Length -gt [IO.Path]::GetPathRoot($full).Length) { $full = $full.TrimEnd('\') }
    return $full
}
$root = ConvertTo-RuntimePath (Resolve-Path -LiteralPath $InstallRoot).Path
$backup = ConvertTo-RuntimePath $BackupPath
$utf8 = New-Object Text.UTF8Encoding($false)
$maximumBytes = 128GB
# The names an Agent Rocko installation may own: the plain name, or `linbox-Agent_Rocko_<suffix>` for a copy or a release.
$ownedDistroPattern = '^linbox-Agent_Rocko(?:_[A-Za-z0-9][A-Za-z0-9_-]{0,47})?$'
$hostFiles = @('AgentRocko.exe', 'AgentRockoRuntime.exe', 'app.json', 'artifact-manifest.json',
    'webview.dll', 'linux/rootfs.setup_hash', 'linux/rootfs.tar.gz',
    'guardian-state/active.guard', 'guardian-state/wsl-distro.guard',
    'config/product/native-host-build-receipt.json')
$imageName = if ($Format -eq 'tar') { 'runtime.tar' } else { 'ext4.vhdx' }
$allowed = @($imageName) + $hostFiles

function Assert-PlainPath([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            $item = Get-Item -LiteralPath $cursor -Force
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "Runtime backup paths cannot traverse links or junctions: $cursor"
            }
        }
        $parent = [IO.Path]::GetDirectoryName($cursor)
        if ($parent -eq $cursor) { break }
        $cursor = $parent
    }
}

# model_storage_instance.ps1 (this installation's Linux name) checks its own path with this name.
function Assert-Plain([string]$Path) { Assert-PlainPath $Path }

function Assert-FreshDirectory([string]$Path) {
    Assert-PlainPath $Path
    if ((Test-Path -LiteralPath $Path) -or $Path.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase) -or $Path -eq $root) {
        throw 'Use a new backup/restore directory outside the active installation.'
    }
}

function Copy-VerifiedFile([string]$Source, [string]$Destination, [string]$ExpectedHash = '', [long]$ExpectedSize = -1) {
    Assert-PlainPath $Source
    $inputStream = [IO.File]::Open($Source, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    $outputStream = $null
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        if ($inputStream.Length -gt $maximumBytes -or ($ExpectedSize -ge 0 -and $inputStream.Length -ne $ExpectedSize)) {
            throw 'Runtime file size differs from its supported receipt.'
        }
        if ($Destination) {
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Destination)) | Out-Null
            $outputStream = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        }
        $buffer = New-Object byte[] (8MB)
        [long]$total = 0
        while (($count = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
            if ($outputStream) { $outputStream.Write($buffer, 0, $count) }
            $hash.TransformBlock($buffer, 0, $count, $null, 0) | Out-Null
            $total += $count
            if ($total -gt $maximumBytes) { throw 'Runtime backup exceeds its byte bound.' }
        }
        $hash.TransformFinalBlock([byte[]]@(), 0, 0) | Out-Null
        $digest = ([BitConverter]::ToString($hash.Hash)).Replace('-', '').ToLowerInvariant()
        if ($ExpectedHash -and $ExpectedHash -cne $digest) { throw 'Runtime file hash differs from its receipt.' }
        if ($outputStream) { $outputStream.Flush($true) }
        return [ordered]@{ bytes = $total; sha256 = $digest }
    } finally {
        if ($outputStream) { $outputStream.Dispose() }
        $inputStream.Dispose()
        $hash.Dispose()
    }
}

function Stop-OwnedExport([object]$Process) {
    try { $Process.Kill() } catch {
        $failure = $_.Exception.Message
        try { $exited = $Process.HasExited } catch { $exited = $false }
        if (-not $exited) { return "Export client termination is unconfirmed: $failure" }
    }
    try {
        if (-not $Process.WaitForExit(10000)) { return 'Export client termination is unconfirmed after ten seconds.' }
    } catch { return "Export client termination is unconfirmed: $($_.Exception.Message)" }
    return 'Export client exited.'
}

Assert-PlainPath $root
Assert-PlainPath $backup
$watch = [Diagnostics.Stopwatch]::StartNew()
$mutex = $null
$ownsMutex = $false
$exportProcess = $null
$installationLock = $null
try {
    if ($Action -eq 'Backup') {
        Assert-FreshDirectory $backup
        # This installation's own Linux name (guardian-state/wsl-distro.guard, else app.json), not a literal: a copy
        # and a shipped release use `linbox-Agent_Rocko_<suffix>`, and another installation may own the plain name.
        . (Join-Path $PSScriptRoot 'model_storage_instance.ps1')
        $distro = Get-ModelStorageDistro $root
        if ($distro -cnotmatch $ownedDistroPattern) { throw 'Unexpected distro identity.' }
        $registered = @(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' |
            Get-ItemProperty | Where-Object DistributionName -ceq $distro)
        if ($registered.Count -ne 1) { throw 'The registered AR distro does not belong to this installation.' }
        $distroRoot = ConvertTo-RuntimePath $registered[0].BasePath
        Assert-PlainPath $distroRoot
        $generationsRoot = Join-Path $root 'guardian-state/wsl-generations'
        $ownedGeneration = ([IO.Path]::GetDirectoryName($distroRoot) -eq $generationsRoot -and
            [IO.Path]::GetFileName($distroRoot) -cmatch '^(generation|recovery)-[0-9]+$')
        if ($distroRoot -ne $root -and -not $ownedGeneration) {
            throw 'The registered AR distro does not belong to this installation.'
        }
        Assert-PlainPath (Join-Path $distroRoot 'ext4.vhdx')
        $running = ((& wsl.exe --list --running --quiet) -join "`n").Replace([string][char]0, '')
        if ($LASTEXITCODE -ne 0 -or ($running -split '\s+' -contains $distro)) {
            throw 'Shut down AR normally before backing up its runtime.'
        }
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $identity = ([BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes($root)))).Replace('-', '').ToLowerInvariant() }
        finally { $sha.Dispose() }
        $created = $false
        $mutex = New-Object Threading.Mutex($true, "Global\AgentRockoGuardian_$identity", [ref]$created)
        if (-not $created) { throw 'The native guardian is still active.' }
        $ownsMutex = $true
        # Same OS file-sharing lock as the guardian, independent of path casing.
        # Keep the named mutex for older same-path guardians during delivery.
        $lockPath = Join-Path $root 'guardian-state/instance.lock'
        Assert-PlainPath $lockPath
        try {
            $installationLock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate,
                [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        } catch {
            throw "Could not acquire exclusive installation ownership; another guardian/backup may be active: $($_.Exception.Message)"
        }
        $diskBytes = (Get-Item -LiteralPath (Join-Path $distroRoot 'ext4.vhdx')).Length
        if ($Format -eq 'vhd' -and $diskBytes -gt $maximumBytes) {
            throw 'Runtime image exceeds the supported backup budget.'
        }
        [IO.Directory]::CreateDirectory($backup) | Out-Null
        $files = @()
        [long]$aggregate = 0
        # Check/copy the required host envelope before the expensive export.
        foreach ($relative in $hostFiles) {
            $record = Copy-VerifiedFile (Join-Path $root $relative) (Join-Path $backup $relative)
            $aggregate += $record.bytes
            if ($aggregate -ge $maximumBytes) { throw 'Aggregate runtime backup exceeds 128 GiB.' }
            $files += [ordered]@{ path = $relative; bytes = $record.bytes; sha256 = $record.sha256 }
        }
        $imageBudget = $maximumBytes - $aggregate
        if ($Format -eq 'vhd' -and $diskBytes -gt $imageBudget) {
            throw 'Runtime image exceeds the remaining backup budget.'
        }
        # WSL owns its disk handle even for a stopped distro. Use its documented
        # export API; do not weaken file sharing or shut down unrelated distros.
        $image = Join-Path $backup $imageName
        $exportArguments = @('--export', $distro, ('"' + $image + '"'))
        if ($Format -eq 'vhd') { $exportArguments += '--vhd' }
        $exportProcess = Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wsl.exe') -WindowStyle Hidden -PassThru `
            -ArgumentList $exportArguments `
            -RedirectStandardOutput (Join-Path $backup 'export.stdout.log') -RedirectStandardError (Join-Path $backup 'export.stderr.log')
        # Retain an OS handle before waiting. Windows PowerShell 5.1 otherwise
        # loses ExitCode for redirected children after they exit (returns null).
        # The Process owns this handle and releases it in the existing finally.
        $null = $exportProcess.Handle
        $exportWatch = [Diagnostics.Stopwatch]::StartNew()
        while (-not $exportProcess.WaitForExit(1000)) {
            $overBudget = (Test-Path -LiteralPath $image) -and (Get-Item -LiteralPath $image).Length -gt $imageBudget
            if ($overBudget -or $exportWatch.ElapsedMilliseconds -ge 600000) {
                # Terminate only our export child. Retain partial output without
                # a completion manifest; do not shut down unrelated distros.
                $reason = if ($overBudget) { 'WSL export exceeds the remaining backup byte budget.' }
                    else { 'WSL export exceeded ten minutes.' }
                $clientState = Stop-OwnedExport $exportProcess
                throw "$reason $clientState WSL service cancellation is unconfirmed; partial output may still grow and is retained without a completion manifest."
            }
        }
        $exportProcess.WaitForExit()
        if ($exportProcess.ExitCode -ne 0) { throw 'WSL export failed; see the retained export logs.' }
        if ((Get-Item -LiteralPath $image).Length -gt $imageBudget) { throw 'WSL export exceeds the remaining backup byte budget.' }
        $record = Copy-VerifiedFile $image ''
        $files += [ordered]@{ path = $imageName; bytes = $record.bytes; sha256 = $record.sha256 }
        $manifest = [ordered]@{ schema_version = 1; kind = 'offline-ar-runtime'; distro = $distro;
            source_installation = $root; created_at = [DateTime]::UtcNow.ToString('o'); files = $files;
            external_projects_included = $false; browser_cache_included = $false; automatic_activation = $false;
            external_model_storage_included = $false; model_disk_relative_path = 'storage/models.vhdx';
            model_storage_configuration = $(if (Test-Path -LiteralPath (Join-Path $root 'storage/models.guard')) { 'external-ext4' } else { 'legacy-in-runtime' });
            image_capture = 'wsl-export'; image_format = $Format }
        [IO.File]::WriteAllText((Join-Path $backup 'runtime-backup.json'), ($manifest | ConvertTo-Json -Depth 6), $utf8)
    } else {
        $manifestPath = Join-Path $backup 'runtime-backup.json'
        Assert-PlainPath $manifestPath
        if ((Get-Item -LiteralPath $manifestPath).Length -gt 64KB) { throw 'Backup manifest exceeds its bound.' }
        $manifest = [IO.File]::ReadAllText($manifestPath, $utf8) | ConvertFrom-Json
        if ($manifest.schema_version -ne 1 -or $manifest.kind -cne 'offline-ar-runtime' -or [string]$manifest.distro -cnotmatch $ownedDistroPattern) {
            throw 'Unsupported runtime backup manifest.'
        }
        if ($manifest.image_format -cnotin @('tar', 'vhd')) { throw 'Unsupported runtime backup image format.' }
        $imageName = if ($manifest.image_format -eq 'tar') { 'runtime.tar' } else { 'ext4.vhdx' }
        $allowed = @($imageName) + $hostFiles
        $paths = @($manifest.files | ForEach-Object path)
        if ($paths.Count -ne $allowed.Count -or @($paths | Select-Object -Unique).Count -ne $allowed.Count) {
            throw 'Incomplete or duplicate runtime backup inventory.'
        }
        [long]$aggregate = 0
        foreach ($row in $manifest.files) {
            if ($allowed -cnotcontains $row.path -or $row.sha256 -cnotmatch '^[0-9a-f]{64}$' -or
                -not ($row.bytes -is [int] -or $row.bytes -is [long]) -or $row.bytes -lt 0 -or $row.bytes -gt $maximumBytes) {
                throw 'Invalid runtime backup entry.'
            }
            $aggregate += $row.bytes
            if ($aggregate -gt $maximumBytes) { throw 'Aggregate runtime backup exceeds 128 GiB.' }
        }
        $destinationRoot = ''
        if ($Action -eq 'StageRestore') {
            if (-not $RestorePath) { throw 'StageRestore requires a fresh RestorePath.' }
            $destinationRoot = ConvertTo-RuntimePath $RestorePath
            Assert-FreshDirectory $destinationRoot
            if ($destinationRoot.StartsWith($backup + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Restore cannot be inside its backup.' }
            [IO.Directory]::CreateDirectory($destinationRoot) | Out-Null
        }
        foreach ($row in $manifest.files) {
            $destination = if ($destinationRoot) { Join-Path $destinationRoot $row.path } else { '' }
            Copy-VerifiedFile (Join-Path $backup $row.path) $destination $row.sha256 $row.bytes | Out-Null
        }
        if ($destinationRoot) {
            [IO.File]::WriteAllText((Join-Path $destinationRoot 'runtime-backup.json'), ($manifest | ConvertTo-Json -Depth 6), $utf8)
        }
    }
    [ordered]@{ action = $Action; completed = $true; files = $allowed.Count; seconds = [Math]::Round($watch.Elapsed.TotalSeconds, 3);
        active_runtime_changed = $false; automatic_activation = $false } | ConvertTo-Json
} finally {
    if ($exportProcess) { $exportProcess.Dispose() }
    if ($mutex) {
        if ($ownsMutex) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
    if ($installationLock) { $installationLock.Dispose() }
}
