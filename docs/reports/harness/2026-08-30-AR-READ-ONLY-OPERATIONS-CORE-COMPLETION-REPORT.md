# Agent Rocko read-only Operations core completion checkpoint

Date: 2026-08-30

Status: complete and real-browser-qualified

## Outcome

Agent Rocko now has one AR-owned read-only Operations core in the unified shell.
It brings together bounded operation/job/event truth, the exact selected
orchestrator Inbox, worker/component/model-route/global-resource state, a narrow
host snapshot, and sanitized structured logs without mounting donor
controllers or adding another command plane.

This is the read foundation for later operational controls and the Models UI.
It deliberately does not claim that all TQ, Omni, TTS, VME, ComfyUI, or shadow-
dashboard controls have transferred. The served desktop/mobile evidence and
whole-product shutdown receipt are now recorded and close this tranche.

## Mounted AR routes

### Operations Overview

The overview remains a calm route map and current-state summary. It points to
Job Center, Inbox, Observe, and Investigate while stating the donor/AR boundary.
It does not imply that a reserved donor dashboard or mutation surface is live.

### Work > Active -- shared Job Center

The Product State operations directory remains the bounded, page-only source
of operation summaries. An exact selected-operation read can display:

- operation ID, owner, source authority, mode, state, and phase;
- the canonical 16-step lifecycle;
- normalized jobs and their progress truth;
- timeout, cancellation, and cleanup truth;
- exact failure and final-receipt state when available;
- the first chronological event page, bounded to 100 events.

The browser only requests detail for a summary reporting at most 100 jobs and
rechecks the returned job count before rendering. Larger operations get an
explicit message that bounded server-side job paging is required. There is no
unbounded fallback and no Cancel, Retry, Delete, Approve, or model-lifecycle
control.

### Work > Inbox

`orchestrators.read?action=inbox` returns a bounded chronological page for one
exact capsule. The newest page is the default; `before_sequence` is an
exclusive older-page cursor. The contract permits 1 through 100 records and
the browser requests 50.

The UI validates capsule identity, mailbox revision, next sequence, paging
metadata, message type/state/visibility, sender, recipients, artifacts, time,
deadline, and payload structure. The visible payload preview is capped for
display. Inbox is not a global approval queue, and the route does not acquire
approval or lifecycle mutation authority. Exact capsule `read_content` remains
mandatory even when the caller already has `orchestrators:read`.

### Operations > Observe

Observe issues four 25-item supplemental reads plus one narrow host read:

1. `private-workers`;
2. `optional-components`;
3. `model-routes`;
4. `global-resources`;
5. `resources.read?action=host`.

The five requests may run concurrently, staying below the established client
limit of eight. Each source retains its own available/partial/unavailable,
fresh/stale/unknown, completeness, revision/generation, validation, suspension,
omission, and continuation truth. The UI never merges those into a fictional
global snapshot.

The host response is intentionally narrow: observation time, logical CPUs,
RAM, process count, cumulative disk/network counters, and per-device VRAM-used
values only when observed. Missing VRAM observation is labeled unavailable and
is not presented as zero GPUs. No resource control or hidden hardware polling
was added.

### Operations > Investigate

Investigate reads at most 50 already-sanitized structured log records. An
optional exact event-type filter is accepted. The visible fields are content-
free metadata: event identity/type, time, severity, component, safe
correlations, outcome, duration, and redaction/truncation truth. Prompts,
messages, transcripts, media, credentials, and arbitrary exception content do
not cross this view boundary.

The route refreshes on entry or explicit user action, not every Product State
pulse. `Clear view` clears only the current browser presentation and cannot
delete durable log records. The durable tail reader now fills a bounded query
from the active file and newest retained archives, then returns records in
chronological order.

## Shared lifecycle and performance boundary

Operations did not add a route poller. The shell now gives mounted workspaces
an explicit `dispose`, `suspend`, `resume`, and `onProductState` lifecycle.
Active, Inbox, and Observe can react to the already existing shared Product
State pulse while mounted; Investigate remains manual after its initial read.
Owned finite requests use abort signals and epochs so hidden, replaced, or
disposed work cannot commit a stale result.

This keeps one recursive, non-overlapping Product State scheduler for the whole
application. Normal state replacement no longer remounts the Operations route,
which preserves focus and avoids repeated DOM construction. Observe performs
no more than five parallel reads. Supplemental continuation is displayed, not
silently drained, and the Job Center refuses an unbounded job payload.

The strict Operations browser view model enforces closed response shapes,
typed enums, exact identity, safe integer bounds, source-native coordinates,
mailbox/log/item limits, JSON depth/node limits, and safe correlation/resource
fields before render. The finite `OperationsClient` owns no timer, cache,
retry, deduplication, mutation, or domain authority.

## Backend read-plane additions

- `orchestrators.read?action=inbox` with exact capsule authorization,
  chronological newest/older paging, and the closed
  `orchestrator-inbox-page.schema.json` contract;
- `resources.read?action=host` with explicit available/unavailable truth and
  bounded host counters;
- structured log tail completion across current file and newest archives while
  retaining existing query/file/record/archive ceilings;
- generated API examples, OpenAPI, and capability-manifest coverage for the
  new read shapes;
- same-origin serving for `operations-client.js` and
  `operations-view-model.js`.

All of these remain available through the same direct application-service
registry and authenticated remote API. The browser uses the same registry
through its first-party adapter; remote clients can use the public v1 plane on
port 10190.

## Security and capability boundary

The missing first-party scopes added for this source slice are exactly:

- `observability:read`;
- `operations:read`;
- `resources:read`.

Existing `orchestrators:read` and `product-state:read` are reused. The browser
still does not receive `logs:read`, `operations:control`,
`resources:control`, broad history authority, donor engine control, or process
control. Scope is only service admission; exact capsule `read_content` still
governs Inbox.

No Approve, Reject, Cancel, Retry, Recover, Delete, Clear Pending, Cancel All,
Unload, Spawn, Kill, install, update, or model-build action was inferred from a
donor button. Those controls remain gated on typed commands, permissions,
idempotency, receipts, cleanup, resource admission, remote exposure, transfer-
ledger entries, and separate browser qualification.

## Donor and transfer boundary

The four distributions are sources for proven capabilities and exact controls,
not four applications stacked inside AR. This tranche adapts useful read truth
into one AR information architecture and leaves donor ownership behind.
Whole-surface `mount_ready` status remains false unless the exact JSON transfer
ledger proves every required source control; no completion claim in this report
overrides that ledger.

The read mappings relevant to this tranche belong under the shared Job Center,
Inbox, Observe, and Investigate destinations. Unmapped donor controls stay
inventoried. The separate Windows VME build remains ignored; only the Linux
VME source belongs to the unified product.

## Source verification completed

The recorded source gates are:

- focused backend Operations read-plane selection: **30 passed**, with one
  environment-dependent skip;
- focused Operations client/view-model tests: **14/14 passed**;
- complete current UI Node suite after integration: **81/81 passed**;
- focused served-asset and first-party-session selection: **27 passed**;
- final focused backend/contract/ledger/served regression after qualification:
  **66 passed**, with one environment-dependent skip;
- JavaScript syntax, targeted Ruff, and changed-file integrity checks: passed
  at their implementation checkpoints.

These counts overlap and are not summed into a fabricated grand total.

## Real-browser and shutdown qualification completed

The persisted qualification driver is
`tests/browser/qualify_operations_core.py` (22,043 bytes; SHA-256
`2cedb0218acab4903635bd37b75afa811f3269e8c784da11eeb0f85b3eb3fe89`).
It ran against a fresh isolated AR state through the real same-origin served UI
on port 10190. The evidence JSON is
`docs/qualification/2026-08-30-operations-core-live.json` (6,714 bytes;
SHA-256
`3c48f6f4e46a6bbd82737d566b7c3014923b21d6788da5e4e5f63262c56e2af4`).
The JSON binds identical hashes for 13 qualified source files at start and
completion.

The runtime was direct Python 3.13.11, Playwright 1.58.0, and headless Chromium
145.0.7632.6. The 1440 by 1000 desktop pass covered Operations Overview,
Observe, and Investigate plus Work Active and Inbox. It exercised the four
supplemental provider cards, narrow host card, explicit Observe refresh,
page-only Job Center boundary, exact `rocko` Inbox selection, exact sanitized-
log event filter, local-only Clear view, and the absence of donor mutation
controls. The 390 by 844 mobile pass covered Observe, Inbox, and Investigate,
opened and Escape-closed the navigation drawer, and proved that each selected
tab remains visible inside the horizontally bounded tab rail.

Both passes reported no horizontal document overflow. Unexpected console,
page, request, and HTTP failure sets were all empty. Expected owned finite-read
cancellations caused by route disposal/shutdown remain explicit in the JSON:
one desktop Product State cancellation and three mobile Product State,
supplemental, and host-resource cancellations. They are not hidden or
misclassified as product failures.

The desktop screenshot is
`docs/qualification/2026-08-30-operations-core-desktop.png` (135,723 bytes;
SHA-256
`eb0278a9f8381fed765c12bf00b68176c03d592f9e605aad1e3ca2795c80631f`).
The mobile screenshot is
`docs/qualification/2026-08-30-operations-core-mobile.png` (57,857 bytes;
SHA-256
`5a9b39b6bcc35c409aeff4001535dfaa8e19b6880b4fa206df68d4f3182ce55d`).

Whole-product Stop returned receipt
`shutdown-operations-live-qualification`, canonical SHA-256
`aaa5a0444075fae23beffed19454e71deef48a2ba73d9fd80a50dbccb9d65a5a`,
with `clean: true`, two participant results, zero managed process results,
empty `survivors`, and empty `cgroup_survivor_pids`. The server exited with
status zero, port 10190 closed, and the post-run query found zero matching
qualification Python processes.

The supported in-app browser connection was tried first as required, but its
bootstrap rejected its own `node:process` import in this CLI runtime. The
repository's current qualification-only Playwright path was therefore used as
the bounded fallback; this tranche did not add it as a mandatory UI runtime
dependency. That statement describes only this UI qualification runner. It
does not satisfy or cancel the separate product requirement for optional,
Rocko-callable mediated Playwright/browser automation, whose production
binding was still absent at this checkpoint. During qualification the runner
exposed one real Chromium compatibility defect in the HTML
`pattern` value for the event-type filter; the hyphen is now escaped for the
current HTML `v`-flag pattern grammar. Visual review also exposed a mobile
navigation issue in which a trailing active tab could remain outside the
visible tab rail; the shell now scrolls only that rail far enough to keep the
selected tab visible, and the final pass asserts it. Earlier locator/status
expectation mismatches were corrected in the qualification driver and are not
presented as product failures.

## Dependency, runtime, and resource result

This tranche adds no product dependency. It continues to use one direct
Agent Rocko Python, no default venv, and the existing shared dependency set. It
adds no second interpreter, donor environment, npm runtime dependency, daemon,
private service, public listener, or port. All remote access remains behind the
one AR ingress on port 10190.

No local or hosted model was invoked or downloaded. No GGUF, safetensors,
ComfyUI workflow, TTS voice/model, Omni model, VME render, inference engine, or
CLI model path ran. No GPU workload was needed. The portable Linux image was
not rebuilt in this source operation.

## Remaining boundary and next move

The read-only Operations core is complete at its stated boundary. Deliberate
future Operations work includes bounded server-side job paging above 100 jobs, a
global approval directory and typed approval controls, effectful lifecycle
commands, deeper continuation UX, and richer hardware metrics only when their
own authorities exist.

The next UI tranche is **Models**. It
must unify model discovery, download/install/update truth, loading/routing, and
optional engines without automatic expensive builds, dependency duplication,
a second Python/venv, a competing scheduler, or extra public ports. Creator
controls remain later exact transfer slices.
