[CmdletBinding()]
param(
    [ValidateSet('default', 'openrouter', 'openrouter-32k', 'openrouter-gpt-32k', 'openrouter-gpt41-32k', 'codex-grok', 'grok-codex')]
    [string]$Profile = 'default',

    [ValidateRange(1024, 65535)]
    [int]$DebugPort = 9229,

    [switch]$EndpointQualification
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$launcher = Join-Path $repoRoot 'AgentRocko.exe'
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw "Agent Rocko launcher is missing: $launcher"
}

# The path a Windows file has inside WSL (a drive letter becomes /mnt/<letter>). Nothing here names a drive or a person.
function ConvertTo-WslMountPath([string]$WindowsPath) {
    if ($WindowsPath -notmatch '^([A-Za-z]):[\x5C/](.*)$') { throw "Not a local drive path: $WindowsPath" }
    '/mnt/' + $Matches[1].ToLowerInvariant() + '/' + $Matches[2].Replace('\', '/').TrimEnd('/')
}

$occupied = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalPort -in 10190, $DebugPort }
if ($occupied) {
    throw 'Agent Rocko or its requested WebView debug endpoint is already listening.'
}

$qualificationEnvironment = [ordered]@{}
if ($Profile -in @('openrouter', 'openrouter-32k', 'openrouter-gpt-32k', 'openrouter-gpt41-32k')) {
    $is32kProfile = $Profile -in @('openrouter-32k', 'openrouter-gpt-32k', 'openrouter-gpt41-32k')
    $workerContextTokens = if ($is32kProfile) { '32768' } else { '1048576' }
    $reviewerContextTokens = if ($is32kProfile) { '32768' } else { '1047576' }
    $workerModel = if ($Profile -eq 'openrouter-gpt41-32k') {
        'openai/gpt-4.1'
    } elseif ($Profile -eq 'openrouter-gpt-32k') {
        'openai/gpt-4.1-mini'
    } else {
        'google/gemini-2.5-flash-lite'
    }
    $reviewerModel = if ($Profile -in @('openrouter-gpt-32k', 'openrouter-gpt41-32k')) {
        'google/gemini-2.5-flash-lite'
    } else {
        'openai/gpt-4.1-mini'
    }
    $qualificationEnvironment = [ordered]@{
        AR_ENABLE_MODEL_HARNESS = '1'
        AR_HARNESS_MODEL_TIMEOUT_SECONDS = '120'
        AR_HARNESS_WORKER_TRANSPORT = 'openai_compatible'
        AR_HARNESS_WORKER_PROVIDER_ID = 'openrouter.worker'
        AR_HARNESS_WORKER_ENDPOINT = 'https://openrouter.ai/api/v1'
        AR_HARNESS_WORKER_MODEL = $workerModel
        AR_HARNESS_WORKER_PRIVACY = 'remote_allowed'
        AR_HARNESS_WORKER_CONTEXT_TOKENS = $workerContextTokens
        AR_HARNESS_WORKER_CREDENTIAL_REF = 'openrouter:tq'
        AR_HARNESS_BACKGROUND_SLOTS = if ($Profile -eq 'openrouter-gpt41-32k') { '2' } else { '1' }
        AR_HARNESS_WORKER_DECLARED_CAPACITY = if ($Profile -eq 'openrouter-gpt41-32k') { '3' } else { '2' }
        AR_HARNESS_REVIEWER_TRANSPORT = 'openai_compatible'
        AR_HARNESS_REVIEWER_PROVIDER_ID = 'openrouter.reviewer'
        AR_HARNESS_REVIEWER_ENDPOINT = 'https://openrouter.ai/api/v1'
        # The harness intentionally refuses worker/reviewer aliases to the same
        # endpoint+model pair. Keep one provider credential while exercising an
        # independently identified reviewer route.
        AR_HARNESS_REVIEWER_MODEL = $reviewerModel
        AR_HARNESS_REVIEWER_PRIVACY = 'remote_allowed'
        AR_HARNESS_REVIEWER_CONTEXT_TOKENS = $reviewerContextTokens
        AR_HARNESS_REVIEWER_CREDENTIAL_REF = 'openrouter:tq'
    }
}
elseif ($Profile -in @('codex-grok', 'grok-codex')) {
    $grokWorker = $Profile -eq 'grok-codex'
    $qualificationEnvironment = [ordered]@{
        AR_ENABLE_MODEL_HARNESS = '1'
        AR_HARNESS_MODEL_TIMEOUT_SECONDS = '300'
        AR_HARNESS_WORKER_TRANSPORT = if ($grokWorker) { 'grok_cli' } else { 'codex_cli' }
        AR_HARNESS_WORKER_MODEL = if ($grokWorker) { 'grok-4.6' } else { 'configured-default' }
        AR_HARNESS_WORKER_REASONING_EFFORT = if ($grokWorker) { 'xhigh' } else { '' }
        AR_HARNESS_WORKER_CONTEXT_TOKENS = if ($grokWorker) { '131072' } else { '262144' }
        AR_HARNESS_REVIEWER_TRANSPORT = if ($grokWorker) { 'codex_cli' } else { 'grok_cli' }
        AR_HARNESS_REVIEWER_MODEL = if ($grokWorker) { 'configured-default' } else { 'grok-4.6' }
        AR_HARNESS_REVIEWER_REASONING_EFFORT = if ($grokWorker) { '' } else { 'xhigh' }
        AR_HARNESS_REVIEWER_CONTEXT_TOKENS = if ($grokWorker) { '262144' } else { '131072' }
        # Swapping model roles must keep Codex on its existing AR sign-in home.
        # The worker root has separate .codex and .grok credential directories.
        AR_HARNESS_REVIEWER_CLI_ROOT = if ($grokWorker) { '/var/lib/agent-rocko/harness/native-cli/worker' } else { '/var/lib/agent-rocko/harness/native-cli/reviewer' }
    }
}

if ($EndpointQualification) {
    if ($Profile -notin @('codex-grok', 'grok-codex')) {
        throw 'Endpoint qualification requires an explicitly selected CLI harness profile.'
    }
    $qualificationEnvironment['AR_LM_STUDIO_ENDPOINT'] = 'http://127.0.0.1:1234'
    # The Windows Python that talks to LM Studio: AR_LM_STUDIO_WINDOWS_PYTHON when already set (a /mnt path), else this
    # machine's own python.exe on PATH.
    $windowsPython = $env:AR_LM_STUDIO_WINDOWS_PYTHON
    if (-not $windowsPython) {
        $python = Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -eq $python) { throw 'Endpoint qualification needs a Windows python.exe on PATH, or AR_LM_STUDIO_WINDOWS_PYTHON set to its /mnt path.' }
        $windowsPython = ConvertTo-WslMountPath $python.Source
    }
    $qualificationEnvironment['AR_LM_STUDIO_WINDOWS_PYTHON'] = $windowsPython
    $endpointPool = Join-Path $repoRoot 'artifacts\qa\endpoint-harness-20260907\native-endpoint-pool.json'
    if (-not (Test-Path -LiteralPath $endpointPool -PathType Leaf)) { throw "Endpoint pool file is missing: $endpointPool" }
    $qualificationEnvironment['AR_ENDPOINT_MODEL_POOL'] = ConvertTo-WslMountPath $endpointPool
    $qualificationEnvironment['AR_HARNESS_POOL_PROVIDER_SLOTS'] = 'openrouter=2 lmstudio=2'
}

foreach ($entry in $qualificationEnvironment.GetEnumerator()) {
    [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, 'Process')
}

$wslEntries = @()
if ($env:WSLENV) {
    $wslEntries += $env:WSLENV.Split(':', [System.StringSplitOptions]::RemoveEmptyEntries)
}
foreach ($name in $qualificationEnvironment.Keys) {
    $candidate = "$name/u"
    if ($wslEntries -notcontains $candidate) {
        $wslEntries += $candidate
    }
}
$env:WSLENV = $wslEntries -join ':'
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = "--remote-debugging-port=$DebugPort"

$process = Start-Process `
    -FilePath $launcher `
    -ArgumentList @('--gui', "--edge-webview-switches=--remote-debugging-port=$DebugPort") `
    -WorkingDirectory $repoRoot `
    -PassThru

[pscustomobject]@{
    schema_version = 1
    profile = $Profile
    endpoint_qualification = [bool]$EndpointQualification
    launcher_pid = $process.Id
    started_at = $process.StartTime.ToUniversalTime().ToString('o')
    webview_debug_endpoint = "http://127.0.0.1:$DebugPort"
    webview_debug_transport = 'documented_host_command_line'
    public_ingress = 'http://127.0.0.1:10190'
    secret_values_logged = $false
} | ConvertTo-Json -Compress
