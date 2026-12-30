[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('Prepare','PrepareRuntime','Attach','Detach')][string]$Action,
    [Parameter(Mandatory=$true)][string]$InstallRoot,
    [string]$ExpectedUserSid = '',
    [switch]$RuntimeOnly,
    [switch]$ApproveOnce,
    [string]$GuardianPath = ''
)
# Elevate only the fixed model-disk operation, never the app/model/tool process.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($RuntimeOnly -and $Action -ne 'Attach') { throw 'RuntimeOnly is limited to attaching the owned runtime disk.' }
if ($ApproveOnce -and $Action -ne 'Prepare') { throw 'ApproveOnce applies only to first model disk preparation.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$sid = $identity.User.Value
if ($ExpectedUserSid -and $ExpectedUserSid -cne $sid) {
    throw 'Model storage must be attached by the same Windows user who runs AR.'
}
$root = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $InstallRoot).Path)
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
Assert-Plain $root
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isElevated = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$operationStarted = [Diagnostics.Stopwatch]::StartNew()
function Write-ModelStorageEvent([string]$Stage, [int]$ExitCode = 0, [string]$Message = '', $NativeExitCode = $null,
        [string]$Probe = '', [string]$Disk = '') {
    # Fixed, bounded metadata only; logging must not prevent safe disk cleanup.
    try {
        $log = Join-Path $root 'guardian-state/model-storage.log'
        if (-not (Test-Path -LiteralPath (Split-Path -Parent $log) -PathType Container)) { return }
        Assert-Plain $log
        $prior = "$log.1"
        Assert-Plain $prior
        if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -ge 65536) {
            if (Test-Path -LiteralPath $prior) { Remove-Item -LiteralPath $prior -Force }
            Move-Item -LiteralPath $log -Destination $prior
        }
        $row = [ordered]@{ schema_version=1; observed_at_utc=[DateTime]::UtcNow.ToString('o');
            action=$Action; stage=$Stage; elevated=$isElevated; exit_code=$ExitCode;
            elapsed_ms=[Math]::Round($operationStarted.Elapsed.TotalMilliseconds,3) }
        if ($Stage -in @('failed','approve_once_failed')) {
            # Source355: the elevated window is hidden, so its reason is kept here, one line, at most 300 characters.
            $text = ($Message -replace '\s+', ' ').Trim()
            if ($text.Length -gt 300) { $text = $text.Substring(0, 300) }
            $row.message = $text
            $row.native_exit_code = $NativeExitCode
            # Source357: why the runtimes disk was not found attached, when the mount after it failed.
            if ($Probe) { $row.probe = $Probe }
        } elseif ($Disk -and $Message) {
            $row.message = $Message
        }
        if ($Disk) { $row.disk = $Disk }
        [IO.File]::AppendAllText($log, (($row | ConvertTo-Json -Compress) + "`n"), (New-Object Text.UTF8Encoding($false)))
    } catch { }
}
function Write-ElevatedFailure([DateTime]$Since) {
    # Source355: show the hidden elevated run's failure row in the window the person is looking at.
    try {
        $log = Join-Path $root 'guardian-state/model-storage.log'
        if (-not (Test-Path -LiteralPath $log -PathType Leaf)) { return }
        Assert-Plain $log
        $rows = [IO.File]::ReadAllLines($log)
        for ($index = $rows.Count - 1; $index -ge 0; $index--) {
            $row = $rows[$index] | ConvertFrom-Json
            $names = $row.PSObject.Properties.Name
            if ($names -contains 'message' -and $row.stage -ceq 'failed' -and $row.action -ceq $Action -and
                $row.elevated -eq $true -and [DateTimeOffset]::Parse([string]$row.observed_at_utc).UtcDateTime -ge $Since) {
                $native = if ($null -ne $row.native_exit_code) { " (last native exit code $($row.native_exit_code))" } else { '' }
                Write-Host ("Model storage stopped: {0}{1}" -f $row.message, $native)
                return
            }
        }
    } catch { }
}
function Get-ChildExitCode($Child) {
    # Source355: Windows drops the exit code of a child that ended before it was first read. A missing code is a
    # failure, never success.
    $code = $Child.ExitCode
    if ($null -eq $code) {
        Write-Host 'Windows did not report how the model-disk operation ended; it is treated as failed.'
        return 1
    }
    return [int]$code
}
function Get-NativeWords($Output, [int]$Limit = 300) {
    # Source357: what wsl.exe said, as one line. Its UTF-16 output reaches Windows PowerShell with NULs between the
    # characters; they are removed. A long text keeps its end, where wsl puts the error code.
    $text = ((@($Output) | ForEach-Object { [string]$_ }) -join ' ') -replace "`0", ''
    $text = ($text -replace '\s+', ' ').Trim()
    if ($text.Length -gt $Limit) { $text = '...' + $text.Substring($text.Length - ($Limit - 3)) }
    return $text
}
Write-ModelStorageEvent 'started' 
trap {
    # Source355: an elevated Prepare, PrepareRuntime or Attach that throws leaves its reason in model-storage.log.
    # Logging never blocks: any failure here is ignored and the original error still ends the run.
    $failure = $_
    try {
        $nativeExit = Get-Variable -Name LASTEXITCODE -Scope Global -ValueOnly -ErrorAction SilentlyContinue
        if ($isElevated -and $Action -in @('Prepare','PrepareRuntime','Attach')) {
            Write-ModelStorageEvent 'failed' 1 $failure.Exception.Message $nativeExit
        }
    } catch { }
    break
}
# WSL lets the owning Windows user detach their disk without elevation.
# Retain the exact ownership/UUID/stopped-supervisor checks below; only
# preparation and attachment require a Windows permission prompt.
if ($Action -ne 'Detach' -and -not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    # Single-quoted PowerShell literals are escaped as literals before encoding;
    # portable paths cannot inject a command through spaces or punctuation.
    Write-ModelStorageEvent 'elevation_requested'
    $scriptPath = [Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent($PSCommandPath)
    $rootLiteral = [Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent($root)
    $runtimeArgument = if ($RuntimeOnly) { ' -RuntimeOnly' } else { '' }
    $approvalArgument = if ($ApproveOnce) {
        $guardianLiteral = [Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent($GuardianPath)
        " -ApproveOnce -GuardianPath '$guardianLiteral'"
    } else { '' }
    $command = "`$ErrorActionPreference='Stop'; try { & '$scriptPath' -Action '$Action' -InstallRoot '$rootLiteral' -ExpectedUserSid '$sid'$runtimeArgument$approvalArgument; exit `$LASTEXITCODE } catch { [Console]::Error.WriteLine(`$_); exit 1 }"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    $requestedAt = [DateTime]::UtcNow
    $child = Start-Process -FilePath 'powershell.exe' -Verb RunAs -WindowStyle Hidden -PassThru `
        -ArgumentList @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-EncodedCommand',$encoded)
    $null = $child.Handle  # Source355: hold the handle at once so the child's exit code is kept.
    if ($Action -in @('Prepare','PrepareRuntime')) {
        # Source353: preparing creates, attaches and formats a disk on a drive of unmeasured speed. Wait for as long
        # as the elevated child lives, never a fixed timer that would report failure while the disk is still made.
        $waited = [Diagnostics.Stopwatch]::StartNew()
        while (-not $child.WaitForExit(30000)) {
            Write-Host ("Still preparing the disk... {0} s" -f [int]$waited.Elapsed.TotalSeconds)
        }
        $code = Get-ChildExitCode $child
        if ($code) { Write-ElevatedFailure $requestedAt }
        exit $code
    }
    if (-not $child.WaitForExit(120000)) { throw 'Windows model-disk operation did not finish; AR was not started.' }
    $code = Get-ChildExitCode $child
    if ($code) { Write-ElevatedFailure $requestedAt }
    exit $code
}
if ($Action -in @('Prepare','PrepareRuntime')) {
    $helper = Join-Path $root 'packaging/windows/prepare_model_storage.ps1'
    Assert-Plain $helper
    # A disk or saved choice can appear while the Windows prompt is open. Recover it normally.
    $recovery = $ApproveOnce -and ((Test-Path -LiteralPath (Join-Path $root 'storage/models.vhdx')) -or
        (Test-Path -LiteralPath (Join-Path $root 'storage/models.pending.json')) -or
        (Test-Path -LiteralPath (Join-Path $root 'guardian-state/options.guard')))
    if ($Action -eq 'PrepareRuntime') {
        & $helper -InstallRoot $root -VolumeKind runtimes
    } else {
        & $helper -InstallRoot $root -ActivateEmpty -GuardianOwnsLock
    }
    if ($LASTEXITCODE) {
        Write-ModelStorageEvent 'completed' $LASTEXITCODE
        if ($ApproveOnce) { exit 1 } # Codes 2 and 3 are reserved for successful preparation.
        exit $LASTEXITCODE
    }
    Write-ModelStorageEvent 'completed'
    if ($recovery) { exit 3 } # No registration was attempted. Preserve all option state.
    if ($ApproveOnce) {
        # The guard now contains the bound disk's ID. The normal registrar inherits this token.
        try {
            if (-not $GuardianPath -or [IO.Path]::GetFullPath($GuardianPath) -cne $GuardianPath -or
                -not [string]::Equals([IO.Path]::GetDirectoryName($GuardianPath), $root, [StringComparison]::Ordinal) -or
                [IO.Path]::GetExtension($GuardianPath) -ine '.exe' -or -not (Test-Path -LiteralPath $GuardianPath -PathType Leaf)) {
                throw 'Approve once requires the running guardian executable in this installation.'
            }
            Assert-Plain $GuardianPath
            $registrar = Start-Process -FilePath $GuardianPath -ArgumentList @('--guardian-register-attach', $sid) `
                -WindowStyle Hidden -PassThru
            $null = $registrar.Handle
            # Settings waits up to four five-minute intervals for registration (elevation.rs).
            if (-not $registrar.WaitForExit(1200000)) {
                try { $registrar.Kill() } catch { throw "Approve once registration timed out; could not stop the registrar: $_" }
                throw 'Approve once registration timed out after 20 minutes.'
            }
            $code = Get-ChildExitCode $registrar
            if ($code) { throw "Approve once registration failed (exit $code)." }
        } catch {
            Write-ModelStorageEvent 'approve_once_failed' 1 $_.Exception.Message $null '' 'models'
            exit 2
        }
    }
    exit 0
}
$storage = Join-Path $root 'storage'
function Read-StorageIdentity([ValidateSet('models','runtimes')][string]$Kind) {
    $guardPath = Join-Path $storage "$Kind.guard"
    $imagePath = Join-Path $storage "$Kind.vhdx"
    Assert-Plain $guardPath
    Assert-Plain $imagePath
    if (-not (Test-Path -LiteralPath $guardPath -PathType Leaf) -or (Get-Item -LiteralPath $guardPath).Length -gt 1024 -or
        -not (Test-Path -LiteralPath $imagePath -PathType Leaf)) { throw "Portable $Kind disk identity is missing." }
    $body = [IO.File]::ReadAllLines($guardPath)
    $header = if ($Kind -eq 'models') { "AGENT_ROCKO_MODEL_VOLUME`t1" } else { "AGENT_ROCKO_RUNTIME_VOLUME`t1" }
    if ($body.Count -ne 3 -or $body[0] -cne $header -or
        $body[1] -cnotmatch '^volume_id\t([0-9a-f]{32})$' -or
        $body[2] -cnotmatch '^filesystem_uuid\t[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$') {
        throw "Portable $Kind disk identity is invalid."
    }
    return [pscustomobject]@{ kind=$Kind; image=$imagePath; id=$body[1].Substring(10); uuid=$body[2].Substring(16) }
}
$primary = Read-StorageIdentity $(if ($RuntimeOnly) { 'runtimes' } else { 'models' })
$volumeId = $primary.id
if ($Action -eq 'Attach') {
    $volumes = @($primary)
    if (-not $RuntimeOnly -and (Test-Path -LiteralPath (Join-Path $storage 'runtimes.guard'))) {
        # Validate both identities before touching either disk. One elevation
        # covers the two attachments; the app and models remain unelevated.
        $volumes += Read-StorageIdentity 'runtimes'
    }
    # Source362: Attach is safe to repeat. Each disk is first checked with this installation's own verify script
    # (packaging/linux/model_volume.py or runtime_volume.py inspect), reached through the install root's Linux path as
    # migrate_model_storage.ps1 reaches its Python. The ids go as plain arguments: Windows PowerShell 5.1 drops double
    # quotes inside a native argument, which made the earlier inline probe fail on every run.
    foreach ($volume in $volumes) {
        $entry = if ($volume.kind -eq 'models') { 'model_volume.py' } else { 'runtime_volume.py' }
        $entryPath = Join-Path $root "packaging\linux\$entry"
        Assert-Plain $entryPath
        if (-not (Test-Path -LiteralPath $entryPath -PathType Leaf)) {
            $message = "Cannot check the $($volume.kind) disk: packaging/linux/$entry is missing from this installation."
            Write-Host "Model storage stopped: $message"
            Write-ModelStorageEvent 'failed' 1 $message $null '' $volume.kind
            exit 1
        }
    }
    $instanceHelper = Join-Path $PSScriptRoot 'model_storage_instance.ps1'
    Assert-Plain $instanceHelper
    . $instanceHelper
    $distro = Get-ModelStorageDistro $root
    $savedPreference = $ErrorActionPreference
    $savedOutputEncoding = [Console]::OutputEncoding
    try {
        $ErrorActionPreference = 'Continue'
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $pathOutput = @(& wsl.exe -d $distro -u root --exec wslpath -a $root 2>&1)
        $pathCode = $LASTEXITCODE
    } finally {
        [Console]::OutputEncoding = $savedOutputEncoding
        $ErrorActionPreference = $savedPreference
    }
    $linuxRoot = ((@($pathOutput) | ForEach-Object { [string]$_ }) -join '').Trim()
    if ($pathCode -ne 0 -or $linuxRoot -cnotmatch '^/') {
        # Unlike migrate_model_storage.ps1 (its line 140), the refusal keeps wsl's own words.
        $sentence = "Cannot resolve this installation's Linux path (wsl exit $pathCode)"
        $words = Get-NativeWords $pathOutput (296 - $sentence.Length)
        $message = if ($words) { "${sentence}: $words" } else { "$sentence." }
        Write-Host "Model storage stopped: $message"
        $code = if ($pathCode) { $pathCode } else { 1 }
        Write-ModelStorageEvent 'failed' $code $message $pathCode
        exit $code
    }
    function Test-VolumeAttached($Volume) {
        $entry = if ($Volume.kind -eq 'models') { 'model_volume.py' } else { 'runtime_volume.py' }
        $savedPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $output = @(& wsl.exe -d $distro -u root --exec /usr/local/bin/python3.14 -I -B `
                "$linuxRoot/packaging/linux/$entry" inspect --volume-id $Volume.id --filesystem-uuid $Volume.uuid 2>&1)
            $verified = $LASTEXITCODE -eq 0
        } finally { $ErrorActionPreference = $savedPreference }
        $words = if ($verified) { '' } else { Get-NativeWords $output 200 }
        return [pscustomobject]@{ verified=$verified; words=$words }
    }
    foreach ($volume in $volumes) {
        $probe = Test-VolumeAttached $volume
        if ($probe.verified) {
            Write-ModelStorageEvent 'already_attached' 0 'attached before this run and verified' $null '' $volume.kind
            continue
        }
        $probeWords = $probe.words
        $savedPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $mountOutput = @(& wsl.exe --mount --vhd $volume.image --name "agent-rocko-$($volume.kind)-$($volume.id)" --type ext4 2>&1)
            $mountCode = $LASTEXITCODE
        } finally { $ErrorActionPreference = $savedPreference }
        if ($mountCode -ne 0) {
            $sentence = "Could not attach the $($volume.kind) disk (wsl --mount exit $mountCode)"
            $words = Get-NativeWords $mountOutput (296 - $sentence.Length)
            if ($words -match 'WSL_E_DISK_ALREADY_MOUNTED|WSL_E_USER_VHD_ALREADY_ATTACHED|WSL_E_DISK_ALREADY_ATTACHED') {
                # Attached between the check and the mount, or under this name already: it counts only if it verifies.
                $again = Test-VolumeAttached $volume
                if ($again.verified) {
                    Write-ModelStorageEvent 'already_attached' 0 "wsl said $($Matches[0]); the disk verified as this installation's" $null '' $volume.kind
                    continue
                }
                $probeWords = $again.words
            }
            $message = if ($words) { "${sentence}: $words" } else { "$sentence." }
            Write-Host "Model storage stopped: $message"
            Write-ModelStorageEvent 'failed' $mountCode $message $mountCode $probeWords
            exit $mountCode
        }
        $said = Get-NativeWords $mountOutput
        if ($said) { Write-Host $said }
    }
    Write-ModelStorageEvent 'completed'
    exit 0
}
# Verify the same user's installation and stopped Linux supervisor even when
# this helper is invoked directly. Never unmount a disk under an active app.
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
$uuid = $primary.uuid
& wsl.exe -d $app.distro -u root --exec /usr/local/bin/python3.14 -I -B `
    /usr/local/share/agent-rocko/source/packaging/linux/model_volume.py unbind --volume-id $volumeId --filesystem-uuid $uuid
if ($LASTEXITCODE -ne 0) { throw 'Model storage remains in use or its identity differs; it was not detached.' }
# Relative filename avoids WSL 2.0.14's whitespace unmount bug.
Push-Location -LiteralPath $storage
$savedPreference = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    $unmountOutput = @(& wsl.exe --unmount models.vhdx 2>&1); $status = $LASTEXITCODE
} finally { $ErrorActionPreference = $savedPreference; Pop-Location }
if ($status -ne 0) {
    $sentence = "Could not detach the models disk (wsl --unmount exit $status)"
    $words = Get-NativeWords $unmountOutput (296 - $sentence.Length)
    $message = if ($words) { "${sentence}: $words" } else { "$sentence." }
    Write-Host "Model storage stopped: $message"
    Write-ModelStorageEvent 'failed' $status $message $status
    exit $status
}
$said = Get-NativeWords $unmountOutput
if ($said) { Write-Host $said }
Write-ModelStorageEvent 'completed' $status
exit $status
