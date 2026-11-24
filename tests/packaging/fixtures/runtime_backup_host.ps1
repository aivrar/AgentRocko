# External WSL/registry/process seams only. File I/O, hashing, manifest handling
# and all backup/staging decisions execute the real production script.
param([string]$Script, [string]$OptionsPath)
$ErrorActionPreference = 'Stop'
$options = Get-Content -LiteralPath $OptionsPath -Raw | ConvertFrom-Json
$global:RuntimeBackupFixture = [pscustomobject]@{ Exported = $false; Child = $null }
$heldMutex = $null
$heldInstallationLock = $null

function Get-ChildItem([string]$Path) {
    if ($Path -ne 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss') { throw 'Unexpected registry read' }
    # The registry holds `registered_distro` (default: this installation's own name).
    $name = if ($options.registered_distro) { $options.registered_distro } else { $options.distro }
    [pscustomobject]@{ DistributionName = $name; BasePath = $options.base_path }
}
function Get-ItemProperty {
    param([Parameter(ValueFromPipeline = $true)]$InputObject)
    process { $InputObject }
}
function Get-Item {
    param([string]$LiteralPath, [switch]$Force)
    $item = Microsoft.PowerShell.Management\Get-Item @PSBoundParameters
    if ($item.Name -eq 'ext4.vhdx' -and $options.vhd_bytes -gt 0) {
        [pscustomobject]@{ Length = [long]$options.vhd_bytes; Attributes = $item.Attributes }
    } elseif ($item.Name -eq 'runtime.tar' -and $options.export_mode.StartsWith('oversized')) {
        [pscustomobject]@{ Length = [long](129GB); Attributes = $item.Attributes }
    } else { $item }
}
function wsl.exe {
    if (($args -join ' ') -cne '--list --running --quiet') { throw 'Unexpected WSL command' }
    $global:LASTEXITCODE = 0
    if ($options.running) { $options.distro } else { 'unrelated-user-distro' }
}
function Start-Process {
    param($FilePath, $WindowStyle, [switch]$PassThru, $ArgumentList,
          $RedirectStandardOutput, $RedirectStandardError)
    if ($WindowStyle -ne 'Hidden' -or $ArgumentList[0] -ne '--export' -or
        $ArgumentList[1] -ne $options.distro) { throw 'Unexpected export launch' }
    $destination = $ArgumentList[2].Trim('"')
    [IO.File]::Copy($options.image_fixture, $destination, $false)
    [IO.File]::WriteAllText($RedirectStandardOutput, '')
    [IO.File]::WriteAllText($RedirectStandardError, '')
    $global:RuntimeBackupFixture.Exported = $true
    if ($options.export_mode -in @('real-success', 'real-failure')) {
        $exit = if ($options.export_mode -eq 'real-success') { '0' } else { '17' }
        $global:RuntimeBackupFixture.Child = Microsoft.PowerShell.Management\Start-Process `
            -FilePath "$env:WINDIR\System32\cmd.exe" -WindowStyle Hidden -PassThru `
            -ArgumentList @('/c', 'exit', $exit) -RedirectStandardOutput $RedirectStandardOutput `
            -RedirectStandardError $RedirectStandardError
        return $global:RuntimeBackupFixture.Child
    }
    $global:RuntimeBackupFixture.Child = [pscustomobject]@{
        ExitCode = $(if ($options.export_mode -eq 'failed') { 17 } else { 0 })
        Handle = [IntPtr]::Zero
        Pending = $options.export_mode.StartsWith('oversized'); Killed = $false
        HasExited = $false; Mode = $options.export_mode
    }
    $global:RuntimeBackupFixture.Child | Add-Member ScriptMethod WaitForExit {
        param($Timeout)
        if ($null -ne $Timeout) { return (-not $this.Pending) }
    }
    $global:RuntimeBackupFixture.Child | Add-Member ScriptMethod Kill {
        if ($this.Mode -eq 'oversized-race') {
            $this.Pending = $false; $this.HasExited = $true
            throw [InvalidOperationException]::new('Synthetic child exited before Kill')
        }
        if ($this.Mode -eq 'oversized-kill-failure') {
            throw [InvalidOperationException]::new('Synthetic termination denied')
        }
        $this.Killed = $true; $this.Pending = $false; $this.HasExited = $true
    }
    $global:RuntimeBackupFixture.Child | Add-Member ScriptMethod Dispose { }
    $global:RuntimeBackupFixture.Child
}

$code = 0
try {
    if ($options.installation_lock_active) {
        $heldInstallationLock = [IO.File]::Open(
            (Join-Path $options.owner_root 'guardian-state/instance.lock'),
            [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    }
    if ($options.guardian_active) {
        $hash = [Security.Cryptography.SHA256]::Create()
        try {
            $identity = ([BitConverter]::ToString($hash.ComputeHash(
                [Text.Encoding]::UTF8.GetBytes($options.install_root)))).Replace('-', '').ToLowerInvariant()
        } finally { $hash.Dispose() }
        $created = $false
        $heldMutex = New-Object Threading.Mutex($true, "Global\AgentRockoGuardian_$identity", [ref]$created)
        if (-not $created) { throw 'Fixture mutex collision' }
    }
    & $Script -Action $options.action -BackupPath $options.backup_path `
        -RestorePath $options.restore_path -Format $options.format -InstallRoot $options.install_root
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    $code = 41
} finally {
    if ($heldMutex) { $heldMutex.ReleaseMutex(); $heldMutex.Dispose() }
    if ($heldInstallationLock) { $heldInstallationLock.Dispose() }
    [IO.File]::WriteAllText($options.trace_path, (@{
        exported = $global:RuntimeBackupFixture.Exported
        killed = ($null -ne $global:RuntimeBackupFixture.Child -and
            $null -ne $global:RuntimeBackupFixture.Child.PSObject.Properties['Killed'] -and
            $global:RuntimeBackupFixture.Child.Killed)
    } | ConvertTo-Json))
}
exit $code
