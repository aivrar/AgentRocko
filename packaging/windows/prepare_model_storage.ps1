[CmdletBinding()]
param(
    [string]$InstallRoot = '',
    [ValidateRange(1,16384)][int]$MaximumGiB = 1024,
    [switch]$ActivateEmpty,
    [switch]$GuardianOwnsLock,
    [ValidateSet('models','runtimes')][string]$VolumeKind = 'models',
    [string[]]$RuntimeRoots = @()
)
# Create an empty Linux model disk inside the portable folder. Existing model
# data stays untouched; migration/activation are explicit subsequent operations.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $InstallRoot) { $InstallRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$root = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $InstallRoot).Path)
$storage = Join-Path $root 'storage'
$image = Join-Path $storage "$VolumeKind.vhdx"
$guardHeader = if ($VolumeKind -eq 'models') { "AGENT_ROCKO_MODEL_VOLUME`t1" } else { "AGENT_ROCKO_RUNTIME_VOLUME`t1" }
if ($RuntimeRoots.Count -and $VolumeKind -ne 'runtimes') { throw 'Runtime roots apply only to runtime storage.' }
function Assert-Plain([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if ((Test-Path -LiteralPath $cursor) -and
            ((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Model storage cannot traverse a link or junction.'
        }
        $cursor = [IO.Path]::GetDirectoryName($cursor)
    }
}
function Invoke-NativeCapture([scriptblock]$NativeCall) {
    # Source355: keep a native tool's own words for its refusal. Its stdout lines are returned as before; its
    # stderr is still shown, and kept too.
    $nativeSaved = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $nativeItems = @(& $NativeCall 2>&1)
        $nativeCode = $LASTEXITCODE
    } finally { $ErrorActionPreference = $nativeSaved }
    $nativeOut = @($nativeItems | Where-Object { $_ -isnot [Management.Automation.ErrorRecord] })
    $nativeErr = @($nativeItems | Where-Object { $_ -is [Management.Automation.ErrorRecord] } | ForEach-Object { $_.ToString() })
    foreach ($nativeLine in $nativeErr) { [Console]::Error.WriteLine($nativeLine) }
    return [pscustomobject]@{ Out = $nativeOut; Code = $nativeCode; Words = ((@($nativeOut) + $nativeErr) -join ' ') }
}
function Get-NativeRefusal([string]$Sentence, $Native) {
    # Source355: the fixed sentence, the exit code and the tool's words on one line, at most 300 characters. The
    # words keep their end, where a tool's actual error usually is; wsl.exe's NULs are removed.
    $head = "$Sentence Exit $($Native.Code)"
    $words = (([string]$Native.Words -replace "`0", '') -replace '\s+', ' ').Trim()
    if (-not $words) { return "$head." }
    $room = 300 - $head.Length - 2
    if ($words.Length -gt $room) { $words = '...' + $words.Substring($words.Length - ($room - 3)) }
    return "${head}: $words"
}
Assert-Plain $image
if ($image.Contains('"') -or $image.Contains("`r") -or $image.Contains("`n")) { throw 'Unsupported storage path.' }
$resumePrepared = Test-Path -LiteralPath $image
if ($resumePrepared -and -not $ActivateEmpty -and $VolumeKind -eq 'models') { throw 'Model disk already exists; it will not be overwritten.' }
if (Test-Path -LiteralPath (Join-Path $storage "$VolumeKind.guard")) { throw 'Storage already configured.' }
if ($GuardianOwnsLock -and -not $ActivateEmpty) { throw 'Guardian startup may initialize only empty storage.' }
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
    if (-not $GuardianOwnsLock) {
        $lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    }
    if ($VolumeKind -eq 'runtimes') {
        $guardianGate = Join-Path $PSScriptRoot 'runtime_storage_guardian.ps1'
        Assert-Plain $guardianGate
        . $guardianGate
        Assert-RuntimeStorageGuardian $root
    }
    $savedOutputEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $native = Invoke-NativeCapture { & wsl.exe -d $app.distro -u root --exec wslpath -a $root }
    } finally {
        [Console]::OutputEncoding = $savedOutputEncoding
    }
    $linuxRoot = ($native.Out -join '').Trim()
    if ($native.Code -ne 0) { throw (Get-NativeRefusal 'Cannot resolve portable source path.' $native) }
    $volumeScript = if ($VolumeKind -eq 'models') { 'model_volume.py' } else { 'runtime_volume.py' }
    $volumeHelper = "$linuxRoot/packaging/linux/$volumeScript"
    $rootKeys = @('models','content','huggingface','downloads','views')
    if ($VolumeKind -eq 'runtimes') {
        # Prove the small source update is installed before creating any disk.
        $native = Invoke-NativeCapture { & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B -c `
            'import json; from agent_rocko.runtime_storage import TARGETS,validate_layout; validate_layout(); print(json.dumps(sorted(TARGETS)))' }
        $policy = $native.Out -join ''
        if ($native.Code -ne 0) {
            throw (Get-NativeRefusal 'Install the qualified runtime-storage source update before preparing its disk.' $native)
        }
        # Source355: Windows PowerShell 5.1 emits a JSON array as one object, and an if-expression unrolls a one-item
        # array to a bare string; both are enumerated so the roots are always an array of names.
        $supportedRoots = @($policy | ConvertFrom-Json | ForEach-Object { $_ })
        $rootKeys = @(if ($RuntimeRoots.Count) { @($RuntimeRoots | Sort-Object -Unique) } else { $supportedRoots })
        if (-not $rootKeys.Count -or $rootKeys.Count -ne $(if($RuntimeRoots.Count){$RuntimeRoots.Count}else{$supportedRoots.Count}) -or
            @($rootKeys | Where-Object { $_ -cnotmatch '^[a-z_]+$' -or $_ -cnotin $supportedRoots }).Count) {
            throw 'Choose unique supported runtime roots.'
        }
    }
    if ($resumePrepared) {
        # Resume only an already initialized, exactly identified volume. Never
        # format an existing disk, even if first startup was interrupted.
        $pending = Join-Path $storage "$VolumeKind.pending.json"
        Assert-Plain $pending
        if (-not (Test-Path -LiteralPath $pending -PathType Leaf) -or (Get-Item -LiteralPath $pending).Length -gt 4096) {
            throw 'Existing model disk lacks prepared metadata; inspect it before recovery. Nothing was overwritten.'
        }
        $config = Get-Content -LiteralPath $pending -Raw | ConvertFrom-Json
        if ($config.volume_id -cnotmatch '^[0-9a-f]{32}$' -or $config.filesystem_uuid -cnotmatch '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$') {
            throw 'Prepared model identity is invalid.'
        }
        $ErrorActionPreference = 'Continue'
        & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B $volumeHelper inspect --configuration "$linuxRoot/storage/$VolumeKind.pending.json" 2>$null
        $mounted = $LASTEXITCODE -eq 0
        $ErrorActionPreference = 'Stop'
        if (-not $mounted) {
            & wsl.exe --mount --vhd $image --name "agent-rocko-$VolumeKind-$($config.volume_id)" --type ext4
            if ($LASTEXITCODE -ne 0) { throw 'Could not reattach prepared model storage.' }
            & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B $volumeHelper inspect --configuration "$linuxRoot/storage/$VolumeKind.pending.json"
            if ($LASTEXITCODE -ne 0) { throw 'Prepared model disk identity differs; recovery refused.' }
        }
        if (-not $ActivateEmpty) {
            Write-Output 'Prepared runtime disk verified. Existing runtime data was not moved or hidden.'
            return
        }
        & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B $volumeHelper bind --configuration "$linuxRoot/storage/$VolumeKind.pending.json"
        if ($LASTEXITCODE -ne 0) { throw 'Existing model data needs explicit migration before startup.' }
        $id = $config.volume_id
        $uuid = $config.filesystem_uuid
        $guard = Join-Path $storage "$VolumeKind.guard"
        $temporary = "$guard.pending"
        Assert-Plain $temporary
        $utf8 = New-Object Text.UTF8Encoding($false)
        $data = $utf8.GetBytes("$guardHeader`nvolume_id`t$id`nfilesystem_uuid`t$uuid`n")
        $stream = [IO.File]::Open($temporary, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try { $stream.Write($data,0,$data.Length); $stream.Flush($true) } finally { $stream.Dispose() }
        [IO.File]::Move($temporary, $guard)
        Write-Output 'Prepared model disk recovered; no disk was formatted or model copied.'
        return
    }
    if ($ActivateEmpty) {
        & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B $volumeHelper empty
        if ($LASTEXITCODE -ne 0) { throw 'Existing models need migration; no disk was created.' }
    }
    $helper = "$linuxRoot/packaging/linux/initialize_model_volume.py"
    $native = Invoke-NativeCapture { & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B $helper inventory }
    $before = ($native.Out -join "`n")
    if ($native.Code -ne 0) { throw (Get-NativeRefusal 'Cannot inventory block devices.' $native) }
    $before64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($before))
    [IO.Directory]::CreateDirectory($storage) | Out-Null
    $id = [guid]::NewGuid().ToString('N')
    $uuid = [guid]::NewGuid().ToString('D')
    # Publish intended identity before any disk creation/initialization.
    $config = @{schema=1; volume_id=$id; filesystem_uuid=$uuid; roots=$rootKeys}
    if ($VolumeKind -eq 'runtimes') { $config['kind'] = 'runtimes' }
    $pending = Join-Path $storage "$VolumeKind.pending.json"
    $pendingTemporary = "$pending.writing"
    Assert-Plain $pending
    Assert-Plain $pendingTemporary
    $utf8 = New-Object Text.UTF8Encoding($false)
    $bytes = $utf8.GetBytes(($config | ConvertTo-Json -Compress))
    $stream = [IO.File]::Open($pendingTemporary, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($bytes,0,$bytes.Length); $stream.Flush($true) } finally { $stream.Dispose() }
    if (Test-Path -LiteralPath $pending) { [IO.File]::Replace($pendingTemporary, $pending, $null) }
    else { [IO.File]::Move($pendingTemporary, $pending) }
    $script = Join-Path $storage "create-$id.diskpart"
    [IO.File]::WriteAllText($script, "create vdisk file=`"$image`" maximum=$($MaximumGiB * 1024) type=expandable`r`nexit`r`n", [Text.Encoding]::Unicode)
    & diskpart.exe /s $script
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $image -PathType Leaf)) { throw 'Could not create the empty model VHD.' }
    & wsl.exe --mount --vhd $image --bare
    if ($LASTEXITCODE -ne 0) { throw 'Could not attach new VHD. It is retained without formatting.' }
    $initializeArgs = @('-d',$app.distro,'-u','root','--exec','/usr/local/bin/python3.14','-I','-B',$helper,'initialize',
        '--before-base64',$before64,'--bytes',[string]($MaximumGiB * 1GB),'--volume-id',$id,'--filesystem-uuid',$uuid,
        '--roots',($rootKeys -join ','))
    if ($VolumeKind -eq 'runtimes') { $initializeArgs += @('--kind','runtime') }
    & wsl.exe @initializeArgs
    if ($LASTEXITCODE -ne 0) { throw 'Initialization refused. Original model stores are untouched; inspect the retained disk.' }
    # The pending identity is already durable; it cannot activate storage by itself.
    if ($ActivateEmpty) {
        & wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B $volumeHelper bind --configuration "$linuxRoot/storage/$VolumeKind.pending.json"
        if ($LASTEXITCODE -ne 0) { throw 'Empty storage activation refused; prepared disk retained.' }
        $guard = Join-Path $storage "$VolumeKind.guard"
        $text = "$guardHeader`nvolume_id`t$id`nfilesystem_uuid`t$uuid`n"
        $temporary = "$guard.pending"
        Assert-Plain $temporary
        $stream = [IO.File]::Open($temporary, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try { $data = $utf8.GetBytes($text); $stream.Write($data,0,$data.Length); $stream.Flush($true) } finally { $stream.Dispose() }
        [IO.File]::Move($temporary, $guard)
    }
    Write-Output "Empty ext4 $VolumeKind disk prepared. Existing data unchanged. Configuration: $storage\$VolumeKind.pending.json"
} finally {
    if ($lock) { $lock.Dispose() }
}
