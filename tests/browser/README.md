# Production browser qualification replay

The two scripts in this directory exercise the real `serve` composition on
`http://127.0.0.1:10190/`. Phase 1 changes durable Settings, opens exact master
and child Canvases, and stops Agent Rocko through the UI. Phase 2 starts a new
server and browser process over the same state and proves those values survived
the restart. Neither script creates `browser-child`; seed it and its explicit
visibility grant before phase 1.

Run from the repository root with Agent Rocko's direct Python. Python
Playwright and its Chromium browser must already be available; they are test
tools, not shipped product dependencies. Do not create a venv for this replay.
Port 10190 must be free.

## 1. Prepare isolated state

Use a new replay directory rather than deleting or reusing an earlier run. In
PowerShell:

```powershell
$RepoRoot = (Resolve-Path .).Path
$ReplayId = [guid]::NewGuid().ToString('N')
$ReplayRoot = Join-Path $env:TEMP "agent-rocko-browser-state-replay-$ReplayId"
$StateRoot = Join-Path $ReplayRoot 'state'
$Checkpoint = Join-Path $StateRoot 'repository-slice.json'
$EvidenceRoot = Join-Path $ReplayRoot 'evidence'

if (Test-Path -LiteralPath $ReplayRoot) {
  throw "Replay directory already exists: $ReplayRoot"
}
$null = New-Item -ItemType Directory -Path @(
  $StateRoot,
  (Join-Path $ReplayRoot 'run'),
  (Join-Path $ReplayRoot 'logs'),
  (Join-Path $ReplayRoot 'cache'),
  (Join-Path $ReplayRoot 'components'),
  $EvidenceRoot
)
$env:PYTHONPATH = Join-Path $RepoRoot 'src'
python packaging/linux/initialize_state.py --checkpoint $Checkpoint
if ($LASTEXITCODE -ne 0) { throw 'Could not create the isolated checkpoint' }

$ReplayRoot
```

Keep the printed path. Every command in both phases must use this exact
checkpoint and its `state`, `run`, and `logs` children.

## 2. Start the production server

In a server terminal, set `$ReplayRoot` to the path printed above and run:

```powershell
$RepoRoot = (Resolve-Path .).Path
$ReplayRoot = '<absolute replay path from step 1>'
$Checkpoint = Join-Path $ReplayRoot 'state\repository-slice.json'
$env:PYTHONPATH = Join-Path $RepoRoot 'src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:AR_STATE_ROOT = Join-Path $ReplayRoot 'state'
$env:AR_RUN_ROOT = Join-Path $ReplayRoot 'run'
$env:AR_LOG_ROOT = Join-Path $ReplayRoot 'logs'
$env:AR_CACHE_ROOT = Join-Path $ReplayRoot 'cache'
$env:AR_COMPONENT_ROOT = Join-Path $ReplayRoot 'components'
$env:AR_INSTALLED_SOURCE = $RepoRoot
$env:AR_SOURCE_ROOT = $RepoRoot
$env:AR_DISTRO_INSTANCE_ID = 'browser-state-replay'
$env:AR_BUILD_ID = 'browser-state-qualification'
$env:AR_ENABLE_EMBEDDED_ENGINES = '0'
$env:AR_ENABLE_MODEL_HARNESS = '0'
$env:AR_ENABLE_GLOBAL_RESOURCE_BROKER = '0'
$env:AR_REQUIRE_CGROUP_V2 = '0'

python -m agent_rocko.cli serve `
  --checkpoint $Checkpoint `
  --host 127.0.0.1 `
  --port 10190
```

Wait for `Agent Rocko ingress: http://127.0.0.1:10190`. Keep this terminal
open. The disabled optional paths match the persisted qualification and avoid
starting engines, the model harness, the global resource broker, GPUs, or
models.

## 3. Seed the child and visibility grant

In the control terminal, restore the same `$ReplayRoot`, `PYTHONPATH`, and
`AR_STATE_ROOT`. Issue one short-lived credential with only
`orchestrators:manage`. Capture its one-time token directly into memory; do not
print it, put it in a command argument, enable a transcript, or save the issue
response.

```powershell
$RepoRoot = (Resolve-Path .).Path
$ReplayRoot = '<absolute replay path from step 1>'
$EvidenceRoot = Join-Path $ReplayRoot 'evidence'
$env:PYTHONPATH = Join-Path $RepoRoot 'src'
$env:AR_STATE_ROOT = Join-Path $ReplayRoot 'state'
$CredentialId = 'browser-qualification-seeder-v1'

$IssueOutput = & python -m agent_rocko.cli remote-client issue `
  --credential-id $CredentialId `
  --principal-id browser-qualification-seeder `
  --scope orchestrators:manage `
  --expires-seconds 600
if ($LASTEXITCODE -ne 0) { throw 'Seeder credential issuance failed' }
$Issued = $IssueOutput | ConvertFrom-Json
$Token = [string]$Issued.bearer_token

function Invoke-ArOrchestratorAction {
  param([string]$RequestId, [object]$Payload)
  $TimestampNs = (
    [int64]([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) * [int64]1000000
  )
  $Headers = @{
    Accept = 'application/json'
    Authorization = "Bearer $Token"
    'X-Agent-Rocko-Request-Id' = $RequestId
    'X-Agent-Rocko-Timestamp-Ns' = [string]$TimestampNs
  }
  $Response = Invoke-RestMethod `
    -Uri 'http://127.0.0.1:10190/api/v1/orchestrators/actions' `
    -Method Post `
    -Headers $Headers `
    -ContentType 'application/json' `
    -Body ($Payload | ConvertTo-Json -Depth 8 -Compress)
  if ($Response.ok -ne $true) { throw 'Orchestrator seed action was rejected' }
}

try {
  $CreateChild = [ordered]@{
    action = 'create'
    capsule_id = 'browser-child'
    parent_capsule_id = 'rocko'
    capsule_kind = 'sub_orchestrator'
    origin = 'user'
    name = 'Browser Child'
    objective = 'Qualify exact independent browser workspaces.'
    isolation_level = 'logical'
    project_ids = @()
    capability_ids = @('orchestrators.read')
    can_create_children = $false
    max_descendant_depth = 0
    command_id = 'create-browser-qualification-child-v1'
  }
  Invoke-ArOrchestratorAction `
    -RequestId 'browser-qualification-create-child-v1' `
    -Payload $CreateChild

  $GrantChild = [ordered]@{
    action = 'grant'
    grant_id = 'first-party-ui-user-browser-child-canvas-v1'
    subject_capsule_id = 'browser-child'
    grantee_kind = 'user'
    grantee_id = 'user'
    scope_kind = 'capsule'
    scope_id = 'browser-child'
    permissions = @('publish_content', 'read_content')
    expires_at_ns = $null
    command_id = 'grant-first-party-ui-user-browser-child-canvas-v1'
  }
  Invoke-ArOrchestratorAction `
    -RequestId 'browser-qualification-grant-child-v1' `
    -Payload $GrantChild
}
finally {
  $null = & python -m agent_rocko.cli remote-client revoke $CredentialId
  $RevokeExitCode = $LASTEXITCODE
  $Token = $null
  Remove-Variable IssueOutput,Issued,Token,CreateChild,GrantChild -ErrorAction SilentlyContinue
  if ($RevokeExitCode -ne 0) { throw 'Seeder credential revocation failed' }
}
```

The first-party browser principal maps to logical grantee `user/user`.
`canvases:*` service scopes do not confer child visibility, and grants do not
inherit from `rocko`; both `read_content` and `publish_content` are required for
the lazy child Canvas flow. Do not add `control_lifecycle` or grant the browser
`orchestrators:manage`.

## 4. Run phase 1

```powershell
$Phase1 = Join-Path $EvidenceRoot '2026-08-30-browser-state-and-keyed-workspaces-phase1.json'
$Desktop = Join-Path $EvidenceRoot '2026-08-30-browser-state-and-keyed-workspaces-desktop.png'
python tests/browser/qualify_browser_state_phase1.py $Phase1 $Desktop
if ($LASTEXITCODE -ne 0) { throw 'Browser qualification phase 1 failed' }
```

Phase 1 clicks whole-product Stop and requires port 10190 to close. Do not
delete, copy, or reseed the state after it passes.

## 5. Restart the same state and run phase 2

In the original server terminal, preserve every state/source/build path from
step 2 but assign a new process-instance identity before rerunning `serve`:

```powershell
$env:AR_DISTRO_INSTANCE_ID = 'browser-state-replay-phase-2'
python -m agent_rocko.cli serve `
  --checkpoint $Checkpoint `
  --host 127.0.0.1 `
  --port 10190
```

This mirrors a real stopped-product restart: durable state is identical, while
the process/containment identity and shutdown receipt are new. After the
ingress-ready line, run in the control terminal:

```powershell
$Phase2 = Join-Path $EvidenceRoot '2026-08-30-browser-state-and-keyed-workspaces-phase2.json'
$Mobile = Join-Path $EvidenceRoot '2026-08-30-browser-state-and-keyed-workspaces-mobile.png'
python tests/browser/qualify_browser_state_phase2.py $Phase1 $Phase2 $Mobile
if ($LASTEXITCODE -ne 0) { throw 'Browser qualification phase 2 failed' }
```

Phase 2 opens a fresh browser context, compares durable Canvas fields with the
phase-1 JSON, checks persisted Settings and mobile focus/inert behavior, and
performs another clean whole-product Stop.

## Evidence

A successful replay produces two JSON records and two PNGs beneath the
isolated evidence directory. The JSON records include script/source hashes,
browser runtime, request and cancellation accounting, exact workspace state,
screenshots hashes, a canonical shutdown-receipt hash with exact zero-survivor
arrays, and confirmation that the listener closed. Each run hashes its script
and all qualified shell files at start and completion; phase 2 also requires
the exact phase-1 source hash set. Routine replays should not overwrite the checked-in evidence
under `docs/qualification/`; replace those files only as an intentional,
reviewed evidence refresh.

Bearer credentials and authorization headers must never appear in console
capture, transcripts, screenshots, JSON evidence, shell history arguments, or
logs. The issuance response above is held only in local variables, the
credential is revoked immediately after the two seed actions, and the token is
cleared before either browser script runs.

## Conversation and read-only Work replay

`qualify_conversation_work_slice.py` is a separate self-contained replay for
ADR 0055. It creates and retains its own fresh temporary state, starts a
credential-free deterministic OpenAI-compatible fixture on one private dynamic
loopback port, owns two real `serve` lifecycles on public port 10190, and uses
the first-party UI only. It does not need the manual child seeding above because
this replay exercises the master `rocko` capsule.

Port 10190 must be free and the interpreter must be direct, not inside a venv:

```powershell
python tests/browser/qualify_conversation_work_slice.py `
  docs/qualification/2026-08-30-conversation-and-read-only-work-served-ui.json `
  docs/qualification/2026-08-30-conversation-and-read-only-work-desktop.png `
  docs/qualification/2026-08-30-conversation-and-read-only-work-mobile.png
if ($LASTEXITCODE -ne 0) { throw 'Conversation and Work replay failed' }
```

The replay proves 150 provider events with visible processing beyond 128,
canonical completed and explicitly stopped/cancelled turns, both Work mounts,
restart hydration without provider replay, desktop and 390 x 844 mobile layout,
bounded visible owned request cancellations, zero unexpected browser/HTTP
errors, two clean shutdown receipts, empty survivor/cgroup arrays, and final
listener closure. It hashes the script plus the exact relevant UI, ingress,
application-service, transcript, harness-event, and provider source files at
start and completion. Failed attempts write no official evidence; their fresh
temporary state is retained for diagnosis rather than silently deleted.

## Read-only Operations core replay

`qualify_operations_core.py` is the bounded served-browser gate for ADR 0056.
Run it from a direct Python, outside a venv, against a fresh isolated AR server
already listening on the one public port 10190. For this read-only gate, start
that server with embedded engines, the model harness, and the optional global
resource broker disabled; do not start donor services or a model/GPU workload.

```powershell
python tests/browser/qualify_operations_core.py
if ($LASTEXITCODE -ne 0) { throw 'Operations core replay failed' }
```

The replay covers Operations Overview/Observe/Investigate and Work
Active/Inbox at 1440 x 1000, then Observe/Inbox/Investigate plus mobile drawer
and selected-tab visibility at 390 x 844. It asserts finite request behavior,
five Observe cards, explicit manual refresh, exact selected-capsule Inbox,
page-only Job Center truth, sanitized log filtering/local-only Clear view, no
donor command buttons, no horizontal document overflow, and empty unexpected
console/page/request/HTTP failure sets. Expected aborts from owned route reads
remain visible in the evidence. Finally, it invokes the guarded UI Stop,
requires a clean receipt and empty survivor arrays, and proves port 10190
closed. It writes the JSON and two PNG files under `docs/qualification/` whose
names begin `2026-08-30-operations-core` and binds the script plus qualified
source hashes.

## Models Install replay

`qualify_models_install.py` is the bounded Playwright gate for the first live
Models UI tranche. Start a fresh isolated server on port 10190 with embedded
engines, model harness, and global broker disabled, then run:

```powershell
python tests/browser/qualify_models_install.py
if ($LASTEXITCODE -ne 0) { throw 'Models Install replay failed' }
```

It verifies the 35-offer catalog, direct Python 3.14.7/no-default-venv/no-
automatic-work contract, search, exact selection, no-effect preflight,
listbox keyboard movement, refresh focus, desktop/mobile layout, navigation,
browser diagnostics, clean product Stop, and final listener closure. It starts
no model, GPU, engine, download, install, or build operation.

`qualify_models_runtime_views.py` is the companion bounded gate for `Models >
Loaded` and `Models > Routes`. Run it against the same kind of fresh,
engine-disabled isolated server:

```powershell
python tests/browser/qualify_models_runtime_views.py
if ($LASTEXITCODE -ne 0) { throw 'Models runtime views replay failed' }
```

It checks the worker/model-definition truth boundary, canonical worker and
reviewer routes, absence of lifecycle commands, finite manual refresh and
focus retention, desktop/mobile layout, clean diagnostics, and product-owned
zero-survivor shutdown. It does not load or contact a model.

## Full unified UI replay

`qualify_full_ui.py` is the bounded final shell gate. By default it creates a
fresh isolated checkpoint, starts the one production server on port 10190 with
embedded engines, the model harness, and the global broker disabled, runs the
qualification, stops the product through its guarded UI control, and removes
the successful temporary state. Port 10190 must be free and the interpreter
must be direct, not inside a venv:

```powershell
python tests/browser/qualify_full_ui.py
if ($LASTEXITCODE -ne 0) { throw 'Full unified UI replay failed' }
```

The replay visits all 53 declared workspace/tab routes at 1440 x 900,
1024 x 768, and 760 x 800. These are desktop, compact-desktop, and narrow-
desktop gates; this replay deliberately does not claim phone/mobile support.
It checks route and tab identity, non-reserved content, control labelling,
duplicate IDs, nested interactive elements, horizontal overflow, keyboard and
focus behavior, all nine durable themes and their primary/secondary contrast,
bounded rapid navigation (including Create and Media local-tab churn), a
desktop-only representative matrix of typed/local controls that performs no
effectful work, browser/HTTP/request diagnostics, finite request counts,
screenshots, and an exact clean shutdown receipt. It never clicks an install,
download, model-load, generation, render, or browser-navigation command.

Successful output is written to:

- `docs/qualification/2026-09-01-full-unified-ui-live.json`
- `docs/qualification/2026-09-01-full-unified-ui-desktop.png`
- `docs/qualification/2026-09-01-full-unified-ui-compact.png`
- `docs/qualification/2026-09-01-full-unified-ui-narrow.png`
- `docs/qualification/2026-09-01-full-unified-ui-server.log`

Use `--attach` only when an isolated Agent Rocko server is already listening
on 10190 and the replay is authorized to stop that exact server. Attached mode
does not create a server log; all other evidence paths and shutdown checks stay
the same.
