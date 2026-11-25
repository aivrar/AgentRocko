[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$CandidateGeneration,
    [Parameter(Mandatory = $true)]
    [ValidateSet('Relocated', 'Fresh', 'Mixed')]
    [string]$Mode,
    [Parameter(Mandatory = $true)]
    [string]$Evidence,
    [string]$FreshEvidence = '',
    [string]$RelocatedEvidence = '',
    [string]$FreshQualifierPath = '',
    [string]$FreshQualifierSha256 = ''
)

$ErrorActionPreference = 'Stop'
$repoRoot = [System.IO.Path]::GetFullPath(
    (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
)
$portableRoot = [System.IO.Path]::GetFullPath(
    (Join-Path $repoRoot 'build\portable')
)
$qualificationWorkRoot = [System.IO.Path]::GetFullPath(
    (Join-Path $repoRoot 'build\qualification-work')
)
$qualificationEvidenceRoot = [System.IO.Path]::GetFullPath(
    (Join-Path $repoRoot 'docs\qualification')
)

function Get-PortableRootfsSha256([string]$Path) {
    # Large rootfs files need bounded sequential I/O, including on USB HDDs.
    $stream = [System.IO.FileStream]::new($Path, [System.IO.FileMode]::Open,
        [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read,
        (8 * 1024 * 1024), [System.IO.FileOptions]::SequentialScan)
    try {
        $hasher = [System.Security.Cryptography.SHA256]::Create()
        try {
            return [System.BitConverter]::ToString($hasher.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
        }
        finally { $hasher.Dispose() }
    }
    finally { $stream.Dispose() }
}

function Invoke-ResourceInitializer([string[]]$ResourceInitializerArguments, [string]$DiagnosticsPath) {
    # Windows PowerShell turns native stderr into ErrorRecord objects. Progress
    # on stderr must not abort a successful initializer or corrupt its JSON.
    if (Test-Path -LiteralPath $DiagnosticsPath) {
        throw "Resource initializer diagnostics must use a fresh path"
    }
    $savedErrorPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $resourceInitializerOutput = @(& wsl.exe @resourceInitializerArguments 2> $DiagnosticsPath)
        $resourceInitializerExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $savedErrorPreference
    }
    $diagnostics = if (Test-Path -LiteralPath $DiagnosticsPath) {
        [string](Get-Content -LiteralPath $DiagnosticsPath -Raw)
    } else { '' }
    return [pscustomobject]@{
        Output = $resourceInitializerOutput
        ExitCode = $resourceInitializerExitCode
        Diagnostics = $diagnostics
    }
}

function Test-SamePath([string]$Left, [string]$Right) {
    return [System.StringComparer]::OrdinalIgnoreCase.Equals(
        [System.IO.Path]::GetFullPath($Left),
        [System.IO.Path]::GetFullPath($Right)
    )
}

function Assert-RealDirectory([string]$Path, [string]$Description) {
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        throw "$Description is not a directory: $Path"
    }
    $item = Get-Item -LiteralPath $Path -Force
    if (
        -not $item.PSIsContainer -or
        ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    ) {
        throw "$Description must be a real non-reparse directory: $Path"
    }
}

function Assert-PlainFile([string]$Path, [string]$Description) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "$Description is missing: $Path"
    }
    $item = Get-Item -LiteralPath $Path -Force
    if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "$Description cannot be a link or reparse point: $Path"
    }
}

function ConvertTo-MountedPath([string]$Path) {
    $absolute = [System.IO.Path]::GetFullPath($Path)
    if ($absolute -notmatch '^[A-Za-z]:\\') {
        throw "Qualification input must be on a mounted Windows drive: $Path"
    }
    return '/mnt/' + $absolute.Substring(0, 1).ToLowerInvariant() + $absolute.Substring(2).Replace('\', '/')
}

function Assert-FreshQualifier([string]$Path, [string]$Sha256) {
    Assert-PlainFile $Path 'External Fresh qualifier'
    $length = (Get-Item -LiteralPath $Path).Length
    if ($length -lt 1 -or $length -gt 1MB -or [IO.Path]::GetExtension($Path) -ine '.py') {
        throw 'External Fresh qualifier must be a bounded Python source file'
    }
    if ($Sha256 -cnotmatch '^[0-9a-f]{64}$' -or
        (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() -cne $Sha256) {
        throw 'External Fresh qualifier differs from approved SHA256'
    }
}

function Read-QualificationJson([string]$Path, [string]$Description) {
    Assert-PlainFile $Path $Description
    $length = (Get-Item -LiteralPath $Path).Length
    if ($length -lt 1 -or $length -gt 1MB) { throw "$Description exceeds its byte bound" }
    return Get-Content -LiteralPath $Path -Raw -Encoding utf8 | ConvertFrom-Json
}

function Get-MixedQualificationInputs(
    [string]$Candidate, [string]$EvidenceRoot, [string]$FreshPath,
    [string]$RelocatedPath, [string]$RootfsSha256, [int64]$RootfsBytes
) {
    $requestPath = Join-Path $Candidate 'rootfs-component-build-request.json'
    $receiptPath = Join-Path $Candidate 'rootfs-component-build-receipt.json'
    $request = Read-QualificationJson $requestPath 'Mixed candidate build request'
    $receipt = Read-QualificationJson $receiptPath 'Mixed candidate build receipt'
    if ($receipt.rootfs_sha256 -cne $RootfsSha256 -or
        $receipt.candidate_build_id -cne "build-$RootfsSha256" -or
        -not (Test-SamePath $receipt.candidate_root $Candidate) -or
        $request.request_sha256 -cne $receipt.build_request_sha256) {
        throw 'Mixed request/receipt does not bind the exact imported candidate'
    }
    $profiles = @{}
    foreach ($entry in @(@('fresh', $FreshPath, 'agent-rocko-fresh-portable-rootfs'),
                        @('relocated', $RelocatedPath, 'agent-rocko-relocated-portable-backend'))) {
        if ([string]::IsNullOrWhiteSpace($entry[1])) { throw 'Mixed mode requires FreshEvidence and RelocatedEvidence' }
        $path = [System.IO.Path]::GetFullPath($entry[1])
        if (-not (Test-SamePath (Split-Path -Parent $path) $EvidenceRoot)) {
            throw 'Mixed profile evidence must be directly under docs/qualification'
        }
        $profile = Read-QualificationJson $path "$($entry[0]) profile evidence"
        $distroPattern = '^linbox-Agent_Rocko-qualify-' + $entry[0] + '-[1-9][0-9]*-[0-9]{8}-[0-9]{6}-[0-9]{7}$'
        if ($profile.status -cne 'passed' -or $profile.qualification -cne $entry[2] -or
            [string]$profile.artifact.sha256 -ine $RootfsSha256 -or
            [int64]$profile.artifact.bytes -ne $RootfsBytes -or
            [string]$profile.wsl_distro -cnotmatch $distroPattern) {
            throw "$($entry[0]) profile evidence does not bind an independently imported exact candidate"
        }
        $profiles[$entry[0]] = $path
    }
    return @{ request_path = $requestPath; receipt_path = $receiptPath;
        request = $request; receipt = $receipt; fresh = $profiles.fresh; relocated = $profiles.relocated }
}

if ($Mode -cne 'Mixed' -and ($FreshEvidence -or $RelocatedEvidence)) {
    throw 'FreshEvidence and RelocatedEvidence are only accepted in Mixed mode'
}

$externalFreshQualifier = $null
if ($FreshQualifierPath -or $FreshQualifierSha256) {
    if ($Mode -cne 'Fresh' -or [string]::IsNullOrWhiteSpace($FreshQualifierPath) -or
        [string]::IsNullOrWhiteSpace($FreshQualifierSha256)) {
        throw 'FreshQualifierPath and FreshQualifierSha256 require Fresh mode and both values'
    }
    $externalFreshQualifier = [System.IO.Path]::GetFullPath($FreshQualifierPath)
    Assert-FreshQualifier $externalFreshQualifier $FreshQualifierSha256
    $externalFreshMountedPath = ConvertTo-MountedPath $externalFreshQualifier
}

function Get-WslDistributionNames([switch]$Running) {
    $arguments = if ($Running) {
        @('--list', '--running', '--quiet')
    }
    else {
        @('--list', '--quiet')
    }
    $names = @(& wsl.exe @arguments) -replace "`0", ''
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        $kind = if ($Running) { 'running' } else { 'registered' }
        throw "Could not enumerate $kind WSL distributions (exit $exitCode)"
    }
    return @(
        $names |
            ForEach-Object { $_.Trim() } |
            Where-Object { $_ }
    )
}

function Assert-QualificationPortsAvailable([int[]]$Ports) {
    foreach ($port in $Ports) {
        $client = [System.Net.Sockets.TcpClient]::new()
        try {
            try {
                $connected = $client.ConnectAsync('127.0.0.1', $port).Wait(5000)
            }
            catch [System.AggregateException] {
                $cause = $_.Exception.InnerException
                if ($cause -is [System.Net.Sockets.SocketException] -and
                    $cause.SocketErrorCode -eq [System.Net.Sockets.SocketError]::ConnectionRefused) {
                    continue
                }
                throw
            }
            if (-not $connected) { throw "Could not check qualification port $port within five seconds" }
            throw "Fresh qualification needs port $port free. Close Agent Rocko or the owning service before retrying; no image import was started."
        }
        finally {
            $client.Dispose()
        }
    }
}

# WSL distros share loopback networking. Fail before hashing/importing a multi-GB
# image; never stop an unrelated listener or mistake it for candidate cleanup.
if ($Mode -ceq 'Fresh') {
    Assert-QualificationPortsAvailable @(10190, 18190, 18291)
}

Assert-RealDirectory $portableRoot 'Portable generation root'
Assert-RealDirectory $qualificationEvidenceRoot 'Qualification evidence root'

$candidateItem = Get-Item -LiteralPath $CandidateGeneration -Force
if (
    -not $candidateItem.PSIsContainer -or
    ($candidateItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
) {
    throw "Candidate generation must be a real non-reparse directory"
}
$candidate = [System.IO.Path]::GetFullPath($candidateItem.FullName)
$candidateParent = [System.IO.Path]::GetFullPath(
    (Split-Path -Parent $candidate)
)
if (-not (Test-SamePath $candidateParent $portableRoot)) {
    throw "Candidate generation must be a direct child of build/portable: $candidate"
}

$evidencePath = [System.IO.Path]::GetFullPath($Evidence)
$evidenceParent = [System.IO.Path]::GetFullPath(
    (Split-Path -Parent $evidencePath)
)
if (-not (Test-SamePath $evidenceParent $qualificationEvidenceRoot)) {
    throw "Qualification evidence must be directly under docs/qualification: $evidencePath"
}
if ([System.IO.Path]::GetExtension($evidencePath) -ine '.json') {
    throw "Qualification evidence must use a .json filename"
}
if (Test-Path -LiteralPath $evidencePath) {
    throw "Qualification evidence path must be fresh: $evidencePath"
}

$requiredFiles = @(
    'AgentRocko.exe',
    'AgentRockoRuntime.exe',
    'app.json',
    'artifact-manifest.json',
    'linux\rootfs.setup_hash',
    'linux\rootfs.tar.gz',
    'webview.dll',
    'guardian-state\active.guard'
)
foreach ($relativePath in $requiredFiles) {
    Assert-PlainFile (Join-Path $candidate $relativePath) "Candidate file $relativePath"
}
if (Test-Path -LiteralPath (Join-Path $candidate 'linux\rootfs.tar.gz.partial')) {
    throw "Candidate still contains an incomplete rootfs export"
}

$rootfsPath = Join-Path $candidate 'linux\rootfs.tar.gz'
$rootfsItem = Get-Item -LiteralPath $rootfsPath -Force
$artifactBytes = [int64]$rootfsItem.Length
if ($artifactBytes -lt 10MB) {
    throw "Candidate rootfs is unexpectedly small: $artifactBytes bytes"
}
Write-Output 'Calculating the portable Linux image SHA-256...'
$rootfsHashTimer = [System.Diagnostics.Stopwatch]::StartNew()
$artifactSha256 = Get-PortableRootfsSha256 $rootfsPath
$rootfsHashTimer.Stop()
Write-Output ("Portable image SHA-256 calculated in {0:N1} seconds." -f $rootfsHashTimer.Elapsed.TotalSeconds)

$manifestPath = Join-Path $candidate 'artifact-manifest.json'
try {
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding utf8 |
        ConvertFrom-Json
}
catch {
    throw "Candidate artifact manifest is not valid JSON: $($_.Exception.Message)"
}
if (
    $null -eq $manifest -or
    $manifest.product -cne 'agent-rocko' -or
    $manifest.release -cne '0.1.0' -or
    $manifest.distro -cne 'linbox-Agent_Rocko' -or
    $manifest.ingress -cne '127.0.0.1:10190' -or
    $manifest.python -cne 'direct-ar-owned-cpython-3.14.7' -or
    $manifest.build_toolchain_included -ne $false
) {
    throw "Candidate artifact manifest does not describe the qualified lean product"
}
if ([string]$manifest.rootfs_sha256 -ine $artifactSha256) {
    throw "Candidate artifact manifest does not bind the observed rootfs SHA-256"
}

$mixedInputs = $null
if ($Mode -ceq 'Mixed') {
    if ($null -eq $manifest.rootfs_component_lifecycle) {
        throw 'Mixed qualification requires a request-bound component candidate'
    }
    $mixedInputs = Get-MixedQualificationInputs $candidate $qualificationEvidenceRoot `
        $FreshEvidence $RelocatedEvidence $artifactSha256 $artifactBytes
}

$activeGuardPath = Join-Path $candidate 'guardian-state\active.guard'
$activeGuardRows = @(Get-Content -LiteralPath $activeGuardPath -Encoding utf8)
$expectedBuildRow = "build_id`tbuild-$artifactSha256"
$expectedRootfsRow = "file`tlinux/rootfs.tar.gz`t$artifactBytes`t$artifactSha256"
if ($activeGuardRows -cnotcontains $expectedBuildRow) {
    throw "Candidate active guardian state does not bind the observed rootfs build ID"
}
if ($activeGuardRows -cnotcontains $expectedRootfsRow) {
    throw "Candidate active guardian state does not bind the observed rootfs bytes and SHA-256"
}

New-Item -ItemType Directory -Path $qualificationWorkRoot -Force | Out-Null
Assert-RealDirectory $qualificationWorkRoot 'Qualification work root'
if (-not (Test-SamePath (Split-Path -Parent $qualificationWorkRoot) (Join-Path $repoRoot 'build'))) {
    throw "Qualification work root escaped the repository build directory"
}

$modeToken = $Mode.ToLowerInvariant()
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss-fffffff')
$temporaryDistro = "linbox-Agent_Rocko-qualify-$modeToken-$PID-$stamp"
$importRoot = [System.IO.Path]::GetFullPath(
    (Join-Path $qualificationWorkRoot $temporaryDistro)
)
if (-not (Test-SamePath (Split-Path -Parent $importRoot) $qualificationWorkRoot)) {
    throw "Temporary WSL import root escaped build/qualification-work"
}
if (Test-Path -LiteralPath $importRoot) {
    throw "Temporary WSL import root must be fresh: $importRoot"
}

$registeredBefore = @(Get-WslDistributionNames)
if ($registeredBefore -contains $temporaryDistro) {
    throw "Temporary WSL distro name is already registered: $temporaryDistro"
}

if ($evidencePath.Length -lt 4 -or $evidencePath[1] -ne ':') {
    throw "Qualification evidence path must be on a mounted Windows drive"
}
$evidenceDrive = $evidencePath.Substring(0, 1).ToLowerInvariant()
$evidenceTail = $evidencePath.Substring(2).Replace('\', '/')
$linuxEvidencePath = "/mnt/$evidenceDrive$evidenceTail"
$installedQualifier = if ($Mode -ceq 'Relocated') {
    '/usr/local/share/agent-rocko/source/packaging/linux/qualify_relocated_backend.py'
}
elseif ($Mode -ceq 'Mixed') {
    '/usr/local/share/agent-rocko/source/packaging/linux/qualify_rootfs_component_candidate.py'
}
else {
    '/usr/local/share/agent-rocko/source/packaging/linux/qualify_fresh_portable.py'
}
$qualifierSource = [ordered]@{ kind = 'installed'; path = $installedQualifier; sha256 = $null }
if ($null -ne $externalFreshQualifier) {
    $installedQualifier = $externalFreshMountedPath
    $qualifierSource = [ordered]@{ kind = 'external_fresh'; path = $installedQualifier;
        sha256 = $FreshQualifierSha256; host_path = $externalFreshQualifier }
}
$coreProfileReceipt = $null
if ($Mode -ceq 'Fresh' -and $null -ne $manifest.rootfs_component_lifecycle) {
    $coreProfileReceipt = Join-Path $candidate 'rootfs-component-build-receipt.json'
    Assert-PlainFile $coreProfileReceipt 'Mixed candidate build receipt'
    $receiptInput = Get-Content -LiteralPath $coreProfileReceipt -Raw -Encoding utf8 | ConvertFrom-Json
    if ($receiptInput.rootfs_sha256 -cne $artifactSha256 -or
        $receiptInput.candidate_build_id -cne "build-$artifactSha256") {
        throw 'Fresh core profile build receipt differs from the imported candidate'
    }
}

$operationError = $null
$qualificationEvidence = $null
$importAttempted = $false
$cleanupFailures = [System.Collections.Generic.List[string]]::new()
$distroAbsenceProved = $false

try {
    New-Item -ItemType Directory -Path $importRoot | Out-Null
    Assert-RealDirectory $importRoot 'Temporary WSL import root'
    if (-not (Test-SamePath (Split-Path -Parent $importRoot) $qualificationWorkRoot)) {
        throw "Temporary WSL import root is not an exact direct child"
    }

    if ($null -ne $externalFreshQualifier) { Assert-FreshQualifier $externalFreshQualifier $FreshQualifierSha256 }
    $importAttempted = $true
    & wsl.exe --import $temporaryDistro $importRoot $rootfsPath --version 2
    $importExitCode = $LASTEXITCODE
    if ($importExitCode -ne 0) {
        throw "WSL candidate import failed with exit $importExitCode"
    }

    if ($Mode -ceq 'Mixed') {
        # Only this independently imported image receives its host-hashed identity.
        # This never creates an installed-component or qualification record.
        $identityScript = @'
import json, os, re, stat, sys, tempfile
from pathlib import Path
target, manifest_path = Path(sys.argv[1]), Path(sys.argv[2])
build_id, expected_distro = sys.argv[3:5]
if re.fullmatch(r'linbox-Agent_Rocko-qualify-mixed-[1-9][0-9]*-[0-9]{8}-[0-9]{6}-[0-9]{7}', expected_distro) is None or os.environ.get('WSL_DISTRO_NAME') != expected_distro:
    raise SystemExit('Mixed identity initialization requires its exact temporary import')
if re.fullmatch(r'build-[0-9a-f]{64}', build_id) is None:
    raise SystemExit('Invalid host-verified build identity')
if manifest_path.is_symlink() or not manifest_path.is_file() or not 1 <= manifest_path.stat().st_size <= 65536:
    raise SystemExit('Unsafe candidate manifest')
manifest = json.loads(manifest_path.read_bytes())
if manifest.get('product') != 'agent-rocko' or manifest.get('schema_version') != '1.0.0' or 'build-' + str(manifest.get('rootfs_sha256', '')).lower() != build_id:
    raise SystemExit('Candidate manifest differs from host-verified image')
if not target.is_absolute() or any(parent.is_symlink() for parent in target.parents):
    raise SystemExit('Unsafe identity path')
payload = (build_id + '\n').encode('ascii')
if target.exists() or target.is_symlink():
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != len(payload) or target.read_bytes() != payload:
        raise SystemExit('Imported image contains an unsafe or different identity')
else:
    descriptor, name = tempfile.mkstemp(prefix='.agent-rocko-build-id.', dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    if os.name == 'posix':
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
'@
        $identityArguments = @('--distribution', $temporaryDistro, '--user', 'root', '--cd', '/', '--',
            'env', '-i', "WSL_DISTRO_NAME=$temporaryDistro", 'HOME=/root',
            'PATH=/usr/local/bin:/usr/bin:/bin', 'LANG=C.UTF-8',
            '/usr/local/bin/python3.14', '-I', '-B', '-c', $identityScript,
            '/etc/agent-rocko-build-id', (ConvertTo-MountedPath $manifestPath), "build-$artifactSha256", $temporaryDistro)
        & wsl.exe @identityArguments
        if ($LASTEXITCODE -ne 0) { throw "Mixed import identity initialization failed with exit $LASTEXITCODE" }
    }

    # The portable product deliberately derives its resource policy from the
    # target host on first start.  A relocated-only check does not run
    # start.sh, so perform that exact first-start initializer before inspecting
    # the installed backend.  Do not bake build-host capacity into rootfs.
    if ($Mode -ceq 'Relocated') {
        $resourceInitializerArguments = @(
            '--distribution',
            $temporaryDistro,
            '--user',
            'root',
            '--cd',
            '/',
            '--',
            'env',
            '-i',
            "WSL_DISTRO_NAME=$temporaryDistro",
            'HOME=/root',
            'PATH=/usr/local/bin:/usr/bin:/bin',
            'LANG=C.UTF-8',
            'PYTHONNOUSERSITE=1',
            'PYTHONDONTWRITEBYTECODE=1',
            '/usr/local/bin/python3.14',
            '/usr/local/share/agent-rocko/source/packaging/linux/configure_resources.py',
            '--output',
            '/var/lib/agent-rocko/resources/config.json'
        )
        $resourceInitializerResult = Invoke-ResourceInitializer -ResourceInitializerArguments $resourceInitializerArguments `
            -DiagnosticsPath (Join-Path $importRoot 'resource-initializer.stderr.log')
        $resourceInitializerOutput = @($resourceInitializerResult.Output)
        $resourceInitializerExitCode = $resourceInitializerResult.ExitCode
        if ($resourceInitializerResult.Diagnostics) { Write-Output $resourceInitializerResult.Diagnostics }
        if ($resourceInitializerExitCode -ne 0) {
            throw "Relocated first-start resource initialization failed with exit $resourceInitializerExitCode"
        }
        try {
            $resourceInitialization = (
                [string]::Join("`n", $resourceInitializerOutput) -replace "`0", ''
            ) | ConvertFrom-Json
        }
        catch {
            throw "Relocated first-start resource initialization did not return valid JSON: $($_.Exception.Message)"
        }
        if (
            $resourceInitialization.status -cne 'created' -or
            $resourceInitialization.path -cne '/var/lib/agent-rocko/resources/config.json' -or
            $resourceInitialization.broker_id -cne 'agent-rocko.global-resource-broker/1' -or
            $resourceInitialization.owner_instance_id -cne 'agent-rocko.local-product'
        ) {
            throw "Relocated first-start resource initialization was not a fresh canonical configuration"
        }
    }

    $qualifierArguments = @(
        '--distribution',
        $temporaryDistro,
        '--user',
        'root',
        '--cd',
        '/',
        '--',
        'env',
        '-i',
        "WSL_DISTRO_NAME=$temporaryDistro",
        'HOME=/root',
        'PATH=/usr/local/bin:/usr/bin:/bin',
        'LANG=C.UTF-8',
        'PYTHONNOUSERSITE=1',
        'PYTHONDONTWRITEBYTECODE=1',
        'AR_HOST=127.0.0.1',
        'AR_ENABLE_MODEL_HARNESS=0',
        'AR_ENABLE_EMBEDDED_ENGINES=0',
        '/usr/local/bin/python3.14',
        $installedQualifier
    )
    if ($Mode -ceq 'Mixed') {
        $mixedEvidenceId = "rootfs-mixed-$PID-$stamp"
        $qualifierArguments += @('--build-request', (ConvertTo-MountedPath $mixedInputs.request_path),
            '--build-receipt', (ConvertTo-MountedPath $mixedInputs.receipt_path),
            '--candidate-root', (ConvertTo-MountedPath $candidate),
            '--fresh-evidence', (ConvertTo-MountedPath $mixedInputs.fresh),
            '--relocated-evidence', (ConvertTo-MountedPath $mixedInputs.relocated),
            '--evidence', $linuxEvidencePath, '--evidence-id', $mixedEvidenceId)
    }
    else {
        $qualifierArguments += @(
            '--expected-distro',
            $temporaryDistro,
            '--artifact-sha256',
            $artifactSha256,
            '--artifact-bytes',
            [string]$artifactBytes,
            '--evidence',
            $linuxEvidencePath
        )
    }
    if ($null -ne $coreProfileReceipt) {
        # This is an input binding for the isolated test, not a qualification or
        # activation record. The installed qualifier validates its full contract.
        $receiptDrive = $coreProfileReceipt.Substring(0, 1).ToLowerInvariant()
        $receiptTail = $coreProfileReceipt.Substring(2).Replace('\', '/')
        $contextPath = Join-Path $importRoot 'fresh-core-context.json'
        $context = [ordered]@{
            schema_version = 1
            profile = 'isolated_core_startup'
            expected_distro = $temporaryDistro
            rootfs_sha256 = $artifactSha256
            rootfs_bytes = $artifactBytes
            build_receipt_path = "/mnt/$receiptDrive$receiptTail"
            build_receipt_sha256 = (Get-FileHash -LiteralPath $coreProfileReceipt -Algorithm SHA256).Hash.ToLowerInvariant()
        }
        [IO.File]::WriteAllText($contextPath, ($context | ConvertTo-Json -Depth 3),
            (New-Object System.Text.UTF8Encoding -ArgumentList $false))
        $contextDrive = $contextPath.Substring(0, 1).ToLowerInvariant()
        $contextTail = $contextPath.Substring(2).Replace('\', '/')
        $qualifierArguments += @('--core-profile-context', "/mnt/$contextDrive$contextTail",
            '--core-profile-context-sha256', (Get-FileHash -LiteralPath $contextPath -Algorithm SHA256).Hash.ToLowerInvariant())
    }
    if ($null -ne $externalFreshQualifier) {
        Assert-FreshQualifier $externalFreshQualifier $FreshQualifierSha256
        $qualifierArguments += @('--qualifier-sha256', $FreshQualifierSha256)
    }
    & wsl.exe @qualifierArguments
    $qualificationExitCode = $LASTEXITCODE
    if ($qualificationExitCode -ne 0) {
        throw "$Mode portable qualification failed with exit $qualificationExitCode"
    }

    Assert-PlainFile $evidencePath 'Qualification evidence'
    try {
        $qualificationEvidence = Get-Content -LiteralPath $evidencePath -Raw -Encoding utf8 |
            ConvertFrom-Json
    }
    catch {
        throw "Qualification evidence is not valid JSON: $($_.Exception.Message)"
    }
    if ($Mode -ceq 'Mixed') {
        if ($qualificationEvidence.status -cne 'passed' -or
            $qualificationEvidence.qualifier_id -cne 'agent-rocko.rootfs-component-qualifier/1' -or
            $qualificationEvidence.evidence_id -cne $mixedEvidenceId -or
            $qualificationEvidence.candidate_build_id -cne "build-$artifactSha256" -or
            $qualificationEvidence.rootfs_sha256 -cne $artifactSha256 -or
            $qualificationEvidence.build_request_sha256 -cne $mixedInputs.request.request_sha256 -or
            $qualificationEvidence.build_receipt_sha256 -cne $mixedInputs.receipt.receipt_sha256) {
            throw 'Mixed evidence does not bind the exact candidate request, receipt and probe'
        }
    }
    else {
        $expectedQualification = if ($Mode -ceq 'Relocated') {
            'agent-rocko-relocated-portable-backend'
        }
        else {
            'agent-rocko-fresh-portable-rootfs'
        }
        if (
            $qualificationEvidence.status -cne 'passed' -or
            $qualificationEvidence.qualification -cne $expectedQualification -or
            $qualificationEvidence.wsl_distro -cne $temporaryDistro -or
            [int64]$qualificationEvidence.artifact.bytes -ne $artifactBytes -or
            [string]$qualificationEvidence.artifact.sha256 -ine $artifactSha256
        ) {
            throw "Qualification evidence does not bind the exact candidate and temporary distro"
        }
        $offers = $qualificationEvidence.account_runtime_offers
        if ($null -eq $offers -or @($offers.PSObject.Properties).Count -ne 3 -or
            $offers.'cli.codex' -cne 'https://pypi.org/pypi/openai-codex/json' -or
            $offers.'cli.claude' -cne 'https://pypi.org/pypi/claude-agent-sdk/json' -or
            $offers.'cli.grok' -cne 'https://x.ai/cli/stable') {
            throw 'Qualification evidence must identify all three fresh account runtime offers'
        }
        if ($null -ne $externalFreshQualifier -and (
            $qualificationEvidence.qualifier_source.kind -cne 'external_fresh' -or
            $qualificationEvidence.qualifier_source.path -cne $externalFreshMountedPath -or
            $qualificationEvidence.qualifier_source.sha256 -cne $FreshQualifierSha256
        )) {
            throw 'Fresh evidence does not bind the approved external qualifier'
        }
    }
}
catch {
    $operationError = $_
}
finally {
    try {
        $registeredNames = @(Get-WslDistributionNames)
        if ($registeredNames -contains $temporaryDistro) {
            $runningNames = @(Get-WslDistributionNames -Running)
            if ($runningNames -contains $temporaryDistro) {
                & wsl.exe --terminate $temporaryDistro | Out-Null
                $terminateExitCode = $LASTEXITCODE
                if ($terminateExitCode -ne 0) {
                    $cleanupFailures.Add(
                        "Could not terminate exact temporary distro $temporaryDistro (exit $terminateExitCode)"
                    )
                }
                try {
                    $runningAfterTerminate = @(Get-WslDistributionNames -Running)
                    if ($runningAfterTerminate -contains $temporaryDistro) {
                        $cleanupFailures.Add(
                            "Exact temporary distro remained running after terminate: $temporaryDistro"
                        )
                    }
                }
                catch {
                    $cleanupFailures.Add($_.Exception.Message)
                }
            }

            & wsl.exe --unregister $temporaryDistro | Out-Null
            $unregisterExitCode = $LASTEXITCODE
            if ($unregisterExitCode -ne 0) {
                $cleanupFailures.Add(
                    "Could not unregister exact temporary distro $temporaryDistro (exit $unregisterExitCode)"
                )
            }
        }
    }
    catch {
        $cleanupFailures.Add($_.Exception.Message)
        if ($importAttempted) {
            & wsl.exe --unregister $temporaryDistro | Out-Null
            $fallbackUnregisterExitCode = $LASTEXITCODE
            if ($fallbackUnregisterExitCode -ne 0) {
                $cleanupFailures.Add(
                    "Fallback exact-distro unregister failed for $temporaryDistro (exit $fallbackUnregisterExitCode)"
                )
            }
        }
    }

    try {
        $remainingNames = @(Get-WslDistributionNames)
        if ($remainingNames -contains $temporaryDistro) {
            $cleanupFailures.Add(
                "Exact temporary distro survived cleanup: $temporaryDistro"
            )
        }
        else {
            $distroAbsenceProved = $true
        }
    }
    catch {
        $cleanupFailures.Add($_.Exception.Message)
    }

    if ($distroAbsenceProved -and (Test-Path -LiteralPath $importRoot)) {
        try {
            if (-not (Test-SamePath (Split-Path -Parent $importRoot) $qualificationWorkRoot)) {
                throw "Refusing import-root deletion outside build/qualification-work"
            }
            $importRootItem = Get-Item -LiteralPath $importRoot -Force
            if (
                -not $importRootItem.PSIsContainer -or
                ($importRootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
            ) {
                throw "Refusing to delete a non-directory or reparse-point import root"
            }
            Remove-Item -LiteralPath $importRoot -Recurse -Force
            if (Test-Path -LiteralPath $importRoot) {
                throw "Temporary WSL import root survived cleanup: $importRoot"
            }
        }
        catch {
            $cleanupFailures.Add($_.Exception.Message)
        }
    }
    elseif (-not $distroAbsenceProved -and (Test-Path -LiteralPath $importRoot)) {
        $cleanupFailures.Add(
            "Import root was retained because exact distro absence was not proved: $importRoot"
        )
    }
}

if ($cleanupFailures.Count -gt 0) {
    $operationMessage = if ($null -eq $operationError) {
        'qualification operation completed before cleanup failed'
    }
    else {
        $operationError.Exception.Message
    }
    throw "$operationMessage; cleanup failures: $([string]::Join('; ', $cleanupFailures))"
}
if ($null -ne $operationError) {
    throw $operationError
}

[ordered]@{
    schema_version = '1.0.0'
    qualification_wrapper = 'agent-rocko.portable-candidate-qualifier/1'
    status = 'passed'
    mode = $Mode
    candidate_generation = $candidate
    artifact = [ordered]@{
        bytes = $artifactBytes
        sha256 = $artifactSha256.ToUpperInvariant()
    }
    evidence = $evidencePath
    qualifier_source = $qualifierSource
    temporary_distro = $temporaryDistro
    temporary_distro_absent = $distroAbsenceProved
    temporary_import_root_absent = -not (Test-Path -LiteralPath $importRoot)
} | ConvertTo-Json -Depth 4
