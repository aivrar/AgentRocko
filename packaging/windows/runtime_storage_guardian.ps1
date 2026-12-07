# Read-only admission for runtime migration. Caller owns instance.lock.
function Assert-RuntimeStorageGuardian([string]$Root) {
    $exe = Join-Path $Root 'AgentRocko.exe'
    Assert-Plain $exe
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Update AR launcher before moving runtimes.' }
    $binaryHash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant()
    $nonce = [Guid]::NewGuid().ToString('N')
    $stdout = Join-Path $Root "guardian-state\runtime-capability-$nonce.out"
    $stderr = Join-Path $Root "guardian-state\runtime-capability-$nonce.err"
    Assert-Plain $stdout
    Assert-Plain $stderr
    function Get-StatusRefusal([string]$Sentence, $ExitCode) {
        # Source355: the time taken, the exit code if any, the stdout size and the start of stderr, read before the
        # files are removed. One line, at most 300 characters; a failure here never blocks the refusal.
        $parts = @()
        try {
            $parts += '{0:0} ms' -f $statusWatch.Elapsed.TotalMilliseconds
            if ($null -ne $ExitCode) { $parts += "exit $ExitCode" }
            $parts += $(if (Test-Path -LiteralPath $stdout -PathType Leaf) { "stdout $((Get-Item -LiteralPath $stdout).Length) bytes" } else { 'no stdout file' })
            if (Test-Path -LiteralPath $stderr -PathType Leaf) {
                $reader = New-Object IO.StreamReader($stderr)
                try { $buffer = New-Object char[] 1024; $count = $reader.Read($buffer, 0, 1024) } finally { $reader.Dispose() }
                $words = ((New-Object string($buffer, 0, $count)) -replace "`0", '' -replace '\s+', ' ').Trim()
                if ($words.Length -gt 200) { $words = $words.Substring(0, 200) }
                if ($words) { $parts += "stderr: $words" }
            }
        } catch { }
        $text = if ($parts.Count) { "$Sentence ($($parts -join ', '))" } else { $Sentence }
        if ($text.Length -gt 300) { $text = $text.Substring(0, 300) }
        return $text
    }
    try {
        $statusWatch = [Diagnostics.Stopwatch]::StartNew()
        $process = Start-Process -FilePath $exe -ArgumentList '--guardian-status' -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput $stdout -RedirectStandardError $stderr
        $process.Handle | Out-Null
        if (-not $process.WaitForExit(15000)) {
            $process.Kill()
            $process.WaitForExit()
            throw (Get-StatusRefusal 'AR launcher storage-capability check timed out; nothing was moved.' $null)
        }
        $process.Refresh()
        if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $stdout) -or
            (Get-Item -LiteralPath $stdout).Length -gt 64KB) {
            throw (Get-StatusRefusal 'AR launcher storage-capability check failed; update the launcher before moving runtimes.' $process.ExitCode)
        }
        $observed = Get-Content -LiteralPath $stdout -Raw | ConvertFrom-Json
    } finally {
        foreach ($path in @($stdout, $stderr)) {
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
        }
    }
    if ($observed.guardian_id -cne 'agent-rocko.windows-guardian/1' -or
        $observed.safe_mode -ne $false -or $observed.pending_replacement -ne $false -or
        $observed.recovery_required -ne $false -or
        -not ($observed.PSObject.Properties.Name -contains 'storage_capabilities')) {
        throw 'Complete the qualified AR launcher update before moving runtimes; the installed launcher cannot safely archive and reattach that disk.'
    }
    $capability = $observed.storage_capabilities
    if ($capability.schema -ne 1 -or $capability.runtime_archive_sha256 -cnotmatch '^[0-9a-f]{64}$' -or
        $capability.runtime_helper_sha256 -cnotmatch '^[0-9a-f]{64}$') {
        throw 'Installed launcher has no valid runtime-storage capability; nothing was moved.'
    }
    $updates = Join-Path $Root 'guardian-state\guardian-updates'
    Assert-Plain $updates
    $matched = $false
    if (Test-Path -LiteralPath $updates -PathType Container) {
        # Only unresolved maintenance is bounded at 64: settled (completed or rolled_back) history never
        # blocks a move. Unknown or unreadable entries count as unresolved. The whole scan is bounded too.
        $entries = @(Get-ChildItem -LiteralPath $updates -Directory -Force | Select-Object -First 4097)
        if ($entries.Count -gt 4096) { throw 'Guardian maintenance inventory exceeds its bound; nothing was moved.' }
        $unresolved = 0
        foreach ($entry in $entries) {
            $record = $null
            if ($entry.Name -cmatch '^[0-9a-f]{64}$') {
                $journal = Join-Path $entry.FullName 'update.json'
                Assert-Plain $journal
                if (Test-Path -LiteralPath $journal -PathType Leaf) {
                    if ((Get-Item -LiteralPath $journal).Length -gt 1MB) { throw 'Guardian maintenance record exceeds its bound.' }
                    $record = Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json
                }
            }
            $phase = $null
            if ($record -is [Management.Automation.PSCustomObject] -and ($record.PSObject.Properties.Name -contains 'phase')) {
                $phase = $record.phase
            }
            if ($phase -cne 'completed' -and $phase -cne 'rolled_back') {
                $unresolved += 1
                if ($unresolved -gt 64) { throw 'Guardian maintenance inventory exceeds its bound; nothing was moved.' }
            }
            if ($phase -cne 'completed' -or -not ($record.PSObject.Properties.Name -contains 'intent') -or
                $null -eq $record.intent -or -not ($record.intent.PSObject.Properties.Name -contains 'candidate_sha256') -or
                $record.intent.candidate_sha256 -cne $binaryHash -or
                -not ($record.PSObject.Properties.Name -contains 'storage_capabilities')) { continue }
            $qualified = $record.storage_capabilities
            if ($null -ne $qualified -and $qualified.schema -eq 1 -and
                $qualified.runtime_archive_sha256 -ceq $capability.runtime_archive_sha256 -and
                $qualified.runtime_helper_sha256 -ceq $capability.runtime_helper_sha256) { $matched = $true }
        }
    }
    if (-not $matched -or (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant() -cne $binaryHash) {
        throw 'No completed qualified guardian handoff matches this launcher and its runtime helpers; nothing was moved.'
    }
}
