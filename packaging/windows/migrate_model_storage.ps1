[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('Inspect','Preflight','Copy','Verify','Activate','Migrate','Abort','CleanupOriginals')][string]$Action,
    [string]$InstallRoot = '',
    [ValidateSet('models','runtimes')][string]$VolumeKind = 'models'
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $InstallRoot) { $InstallRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$root = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $InstallRoot).Path)
$storage = Join-Path $root 'storage'
$pending = Join-Path $storage "$VolumeKind.pending.json"
$guard = Join-Path $storage "$VolumeKind.guard"
function Assert-Plain([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if ((Test-Path -LiteralPath $cursor) -and
            ((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Model migration cannot traverse a link or junction.'
        }
        $cursor = [IO.Path]::GetDirectoryName($cursor)
    }
}
Assert-Plain $pending
$previewOnly = $VolumeKind -eq 'runtimes' -and $Action -eq 'Inspect'
if (($VolumeKind -eq 'runtimes' -and $Action -in @('Copy','Activate')) -or
    ($VolumeKind -eq 'models' -and $Action -in @('Migrate','Abort','Preflight'))) {
    throw 'Use Migrate for runtime storage; the model-storage actions are unchanged.'
}
# Source351: one plain line in this window for every row the Linux side prints. The same rows go to AR's own log
# (Logs page, storage.migration rows), so a closed window or a long silence still leaves the last stage on record.
function Get-MigrationNumber($Row, [string[]]$Names, [string]$Name) {
    # Source351a: a field's number, or $null when the field is missing, null or not a number.
    if (-not ($Names -contains $Name) -or $null -eq $Row.$Name) { return $null }
    $value = 0.0
    if ([double]::TryParse([string]$Row.$Name, [Globalization.NumberStyles]::Float,
            [Globalization.CultureInfo]::InvariantCulture, [ref]$value)) { return $value }
    return $null
}
function Write-MigrationLine([string]$Line) {
    # Source351a (C3, M1): a display line may never fail, block or change what it describes. It runs in the data
    # path under StrictMode and Stop, so the whole body is guarded: a row that is not a recognised shape with every
    # field it needs, or anything that throws, is printed as it came.
    try {
        $row = $null
        if ($Line -and $Line.StartsWith('{')) { try { $row = $Line | ConvertFrom-Json } catch { $row = $null } }
        if ($null -eq $row -or $row -isnot [Management.Automation.PSCustomObject]) { Write-Output $Line; return }
        $names = @($row.PSObject.Properties.Name)
        $phase = if ($names -contains 'phase') { [string]$row.phase } else { '' }
        $elapsed = Get-MigrationNumber $row $names 'elapsed_s'
        if ($null -eq $elapsed) { Write-Output $Line; return }
        $time = (Get-Date).ToString('HH:mm:ss')
        $minutes = [Math]::Round($elapsed / 60, 1)
        if ($phase -eq 'copy') {
            $copied = Get-MigrationNumber $row $names 'copied_bytes'
            $entries = Get-MigrationNumber $row $names 'entries'
            if ($null -eq $copied -or $null -eq $entries) { Write-Output $Line; return }
            $bytesTotal = Get-MigrationNumber $row $names 'bytes_total'
            $entriesTotal = Get-MigrationNumber $row $names 'entries_total'
            $total = if ($null -ne $bytesTotal) { ' of ' + [Math]::Round($bytesTotal / 1GB, 1) } else { '' }
            $count = if ($null -ne $entriesTotal) { "$entries of $entriesTotal" } else { "$entries" }
            Write-Output "$time  Copying: $([Math]::Round($copied / 1GB, 1))$total GB, $count entries, $minutes min so far."
        } elseif ($phase -eq 'stage' -and ($names -contains 'stage') -and [string]$row.stage) {
            $reason = if (($names -contains 'reason') -and $null -ne $row.reason) { ' ' + [string]$row.reason } else { '' }
            Write-Output "$time  Stage: $([string]$row.stage) ($minutes min).$reason"
        } elseif ($phase -eq 'walk' -and ($names -contains 'step') -and [string]$row.step) {
            $entries = Get-MigrationNumber $row $names 'entries'
            if ($null -eq $entries) { Write-Output $Line; return }
            Write-Output "$time  $([string]$row.step): $entries entries so far, $minutes min."
        } else {
            Write-Output $Line
        }
    } catch {
        Write-Output $Line
    }
}
if ($Action -eq 'Preflight') {
    # Source351: counts what would move while AR still runs, before anyone stops it. Read only: no instance lock, no
    # disk attach, nothing written; idle CPU and disk priority inside the distro.
    if ($VolumeKind -ne 'runtimes') { throw 'Preflight is for runtime storage.' }
    $instanceHelper = Join-Path $PSScriptRoot 'model_storage_instance.ps1'
    Assert-Plain $instanceHelper
    . $instanceHelper
    $distro = Get-ModelStorageDistro $root
    if ($distro -cnotmatch '^linbox-Agent_Rocko(?:_[A-Za-z0-9][A-Za-z0-9_-]{0,47})?$') { throw 'Unexpected application distro.' }
    $registered = @(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' |
        Get-ItemProperty | Where-Object DistributionName -CEQ $distro)
    if ($registered.Count -ne 1) { throw 'AR distro registration is missing or ambiguous.' }
    $base = [IO.Path]::GetFullPath($registered[0].BasePath.Replace('\\?\', '')).TrimEnd('\')
    if ($base -ine $root -and -not ([IO.Path]::GetDirectoryName($base) -ieq (Join-Path $root 'guardian-state\wsl-generations') -and
        [IO.Path]::GetFileName($base) -cmatch '^(generation|recovery)-[0-9]+$')) { throw 'AR distro belongs to another installation.' }
    $savedOutputEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $linuxRoot = ((& wsl.exe -d $distro -u root --exec wslpath -a $root) -join '').Trim()
        $wslPathCode = $LASTEXITCODE
    } finally {
        [Console]::OutputEncoding = $savedOutputEncoding
    }
    if ($wslPathCode -ne 0) { throw 'Cannot resolve portable source path.' }
    $drive = New-Object IO.DriveInfo([IO.Path]::GetPathRoot($storage))
    $budget = $drive.AvailableFreeSpace - [Math]::Max(4GB, [Math]::Min(32GB, $drive.TotalSize * 0.02))
    if ($budget -le 0) { throw 'Backing drive needs more free space for runtime migration.' }
    $arguments = @('-d',$distro,'-u','root','--exec','/usr/bin/ionice','-c3','/usr/bin/nice','-n19',
        '/usr/local/bin/python3.14','-I','-B',"$linuxRoot/packaging/linux/migrate_model_storage.py",'preflight',
        '--kind','runtime','--copy-budget-bytes',[string][long]$budget)
    if (Test-Path -LiteralPath $pending -PathType Leaf) {
        $arguments += @('--configuration',"$linuxRoot/storage/$VolumeKind.pending.json")
    }
    Write-Output ("Counting what the runtime disk migration would move. AR keeps running; nothing of the engines " +
        "is changed; one row goes to AR's log.")
    & wsl.exe @arguments | ForEach-Object { Write-MigrationLine $_ }
    if ($LASTEXITCODE -ne 0) { throw 'Preflight refused; the reason is on the line above. Nothing was stopped or changed.' }
    Write-Output ('Preflight passed. The count is an estimate: Migrate counts again once AR is stopped. ' +
        'Shut AR down, then run Migrate.')
    return
}
if (-not $previewOnly -and (-not (Test-Path -LiteralPath $pending -PathType Leaf) -or (Get-Item -LiteralPath $pending).Length -gt 4096)) {
    throw 'Prepare the empty model volume first.'
}
$config = if ($previewOnly) { $null } else { Get-Content -LiteralPath $pending -Raw | ConvertFrom-Json }
if (-not $previewOnly -and ($config.volume_id -cnotmatch '^[0-9a-f]{32}$' -or $config.filesystem_uuid -cnotmatch '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$')) {
    throw 'Invalid model volume identity.'
}
$instanceHelper = Join-Path $PSScriptRoot 'model_storage_instance.ps1'
Assert-Plain $instanceHelper
. $instanceHelper
$app = [pscustomobject]@{distro=(Get-ModelStorageDistro $root)}
if ($app.distro -cnotmatch '^linbox-Agent_Rocko(?:_[A-Za-z0-9][A-Za-z0-9_-]{0,47})?$') { throw 'Unexpected application distro.' }
$registered = @(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' |
    Get-ItemProperty | Where-Object DistributionName -CEQ $app.distro)
if ($registered.Count -ne 1) { throw 'AR distro registration is missing or ambiguous.' }
$base = [IO.Path]::GetFullPath($registered[0].BasePath.Replace('\\?\', '')).TrimEnd('\')
if ($base -ine $root -and -not ([IO.Path]::GetDirectoryName($base) -ieq (Join-Path $root 'guardian-state\wsl-generations') -and
    [IO.Path]::GetFileName($base) -cmatch '^(generation|recovery)-[0-9]+$')) { throw 'AR distro belongs to another installation.' }
$lock = $null
try {
    $lockPath = Join-Path $root 'guardian-state\instance.lock'
    Assert-Plain $lockPath
    $lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    if ($VolumeKind -eq 'runtimes' -and -not $previewOnly) {
        $guardianGate = Join-Path $PSScriptRoot 'runtime_storage_guardian.ps1'
        Assert-Plain $guardianGate
        . $guardianGate
        Assert-RuntimeStorageGuardian $root
    }
    $savedOutputEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $linuxRoot = ((& wsl.exe -d $app.distro -u root --exec wslpath -a $root) -join '').Trim()
        $wslPathCode = $LASTEXITCODE
    } finally {
        [Console]::OutputEncoding = $savedOutputEncoding
    }
    if ($wslPathCode -ne 0) { throw 'Cannot resolve portable source path.' }
    $volumeScript = if ($VolumeKind -eq 'models') { 'model_volume.py' } else { 'runtime_volume.py' }
    $volumeHelper = "$linuxRoot/packaging/linux/$volumeScript"
    if (-not $previewOnly) {
    $ErrorActionPreference = 'Continue'
    & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B $volumeHelper inspect --configuration "$linuxRoot/storage/$VolumeKind.pending.json" 2>$null
    $mounted = $LASTEXITCODE -eq 0
    $ErrorActionPreference = 'Stop'
    if (-not $mounted -and $Action -ne 'Abort') {
        $image = Join-Path $storage "$VolumeKind.vhdx"
        Assert-Plain $image
        if (-not (Test-Path -LiteralPath $image -PathType Leaf)) { throw 'Prepared model VHD is missing.' }
        & wsl.exe --mount --vhd $image --name "agent-rocko-$VolumeKind-$($config.volume_id)" --type ext4
        if ($LASTEXITCODE -ne 0) { throw 'Could not attach the prepared model VHD.' }
        & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B $volumeHelper inspect --configuration "$linuxRoot/storage/$VolumeKind.pending.json"
        if ($LASTEXITCODE -ne 0) { throw 'Prepared disk identity differs; refusing migration.' }
    }
    }
    $command = if ($Action -eq 'CleanupOriginals') { 'cleanup-originals' } else { $Action.ToLowerInvariant() }
    $arguments = @('-d',$app.distro,'-u','root','--exec','/usr/local/bin/python3.14','-I','-B',
        "$linuxRoot/packaging/linux/migrate_model_storage.py",$command)
    if (-not $previewOnly) { $arguments += @('--configuration',"$linuxRoot/storage/$VolumeKind.pending.json") }
    if ($VolumeKind -eq 'runtimes') { $arguments += @('--kind','runtime') }
    if ($Action -in @('Copy','Migrate')) {
        $drive = New-Object IO.DriveInfo([IO.Path]::GetPathRoot($storage))
        $budget = $drive.AvailableFreeSpace - [Math]::Max(4GB, [Math]::Min(32GB, $drive.TotalSize * 0.02))
        if ($budget -le 0) { throw 'Backing drive needs more free space for model migration.' }
        $arguments += @('--copy-budget-bytes',[string][long]$budget)
    }
    if ($Action -eq 'Migrate') {
        Write-Output ('Migrating runtimes to their own disk. This can take hours on this drive. Progress shows here and ' +
            "in AR's log (storage.migration rows). If this window closes, run Migrate again: it resumes from what is recorded.")
    }
    & wsl.exe @arguments | ForEach-Object { Write-MigrationLine $_ }
    if ($LASTEXITCODE -ne 0) { throw 'Model migration did not complete; existing data was retained where reported above.' }
    if ($Action -eq 'Abort') {
        $image = Join-Path $storage 'runtimes.vhdx'
        Assert-Plain $image
        if (Test-Path -LiteralPath $image -PathType Leaf) {
            & wsl.exe --unmount $image
            if ($LASTEXITCODE -ne 0) { Write-Warning 'Migration was aborted and original runtimes are usable. Prepared runtime disk detachment is unconfirmed; keep the portable folder in place.' }
        }
        Write-Output 'Migration aborted; original runtimes are usable. The partial disk was retained if present; it can be removed manually after confirming it is detached.'
    }
    if ($Action -in @('Activate','Migrate')) {
        Assert-Plain $guard
        $header = if ($VolumeKind -eq 'models') { "AGENT_ROCKO_MODEL_VOLUME`t1" } else { "AGENT_ROCKO_RUNTIME_VOLUME`t1" }
        $text = "$header`nvolume_id`t$($config.volume_id)`nfilesystem_uuid`t$($config.filesystem_uuid)`n"
        $utf8 = New-Object Text.UTF8Encoding($false)
        if (Test-Path -LiteralPath $guard) {
            if ([IO.File]::ReadAllText($guard) -cne $text) { throw 'Existing model guard differs.' }
        } else {
            $temporary = "$guard.pending"
            Assert-Plain $temporary
            $bytes = $utf8.GetBytes($text)
            $stream = [IO.File]::Open($temporary, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None)
            try { $stream.Write($bytes, 0, $bytes.Length); $stream.Flush($true) } finally { $stream.Dispose() }
            [IO.File]::Move($temporary, $guard)
        }
    }
} finally {
    if ($lock) { $lock.Dispose() }
}
