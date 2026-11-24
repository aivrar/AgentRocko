# ADR 0056: Read-only Operations core

Date: 2026-08-30

Status: accepted and real-browser-qualified

Update on 2026-08-30: a later narrow normalized control tranche implemented
exact owner-checked cancellation for explicitly registered operation sources
and exact fenced non-forced H2 lease release. The read surfaces in this ADR
remain unchanged; broad generic transition control remains prohibited. See
`docs/foundation/narrow-normalized-control-plane.md`.

## Context

Agent Rocko already had one authenticated first-party application client, one
bounded Product State projection, one recursive non-overlapping Product State
scheduler, selected-orchestrator Conversation, keyed Canvas workspaces, and a
read-only Work baseline. The next UI tranche needed to make current work,
mailboxes, worker/component/model-route/resource truth, and the structured
operation log useful without creating another command plane.

The four donor distributions contain useful operational displays, but they do
not become independent applications inside AR. Copying their controllers would
have reintroduced private ports, competing timers, browser-owned truth, broad
capabilities, and donor-specific process authority. It would also have implied
that controls such as Cancel, Retry, Approve, Reject, Delete, Clear Pending,
Cancel All, Unload, Spawn, or Kill were safe merely because a donor once drew a
button for them. Their exact AR command contracts and permission boundaries are
not established by this read slice.

The Operations foundation also had several concrete read-plane gaps. The
selected capsule mailbox was not available as a bounded application-service
page; host resource truth had no narrow resource action; the operation log's
tail query stopped after the active file instead of filling the requested page
from recent archives; and the browser had no strict Operations client/view
model. These had to be closed without adding a second Python, venv, daemon,
listener, frontend framework, or runtime dependency.

## Decision

1. Agent Rocko owns one read-only Operations core across the existing route
   identities: `Operations > Overview`, `Work > Active`, `Work > Inbox`,
   `Operations > Observe`, and `Operations > Investigate`. The visible cards
   and lists are AR components over canonical application services. No donor
   controller, iframe, daemon, frontend store, private API, or specialist
   process is mounted.
2. `Work > Active` is the shared Job Center. Its directory remains the existing
   bounded Product State operations page, whose counts are explicitly page-
   only. Selecting an operation uses `operations.read` and validates exact
   operation/generation/cursor identity before showing owner, source authority,
   mode, state, phase, the canonical 16-step lifecycle, jobs, progress truth,
   timeout/cancellation/cleanup truth, failures, and one chronological event
   page.
3. One browser detail read requests at most 100 events. The current browser
   renders exact job detail only when the Product State summary says the
   operation contains at most 100 jobs, and it checks the exact response again
   before accepting it. More than 100 jobs is reported as an honest need for a
   future bounded server-side job page; the browser does not request an
   unbounded operation or silently omit jobs. Job mutation, cancellation,
   retry, deletion, approval, and model lifecycle controls are excluded.
4. `orchestrators.read?action=inbox` exposes the exact selected capsule's
   mailbox through direct, authenticated remote, and first-party application-
   service paths. It requires `read_content` on that capsule and returns the
   newest chronological page by default, with an exclusive
   `before_sequence` cursor for older pages. The schema permits 1 through 100
   messages; the UI requests 50, validates mailbox revision and next sequence,
   and shows only bounded message metadata plus a display-truncated payload
   preview. It is not a global approval directory and grants no approve/reject
   action.
5. The public inbox contract is the closed schema
   `contracts/product/orchestrator-inbox-page.schema.json`. Generated OpenAPI,
   API examples, and the capability manifest expose the same shape. Capsule ID,
   sequence, sender, recipients, visibility, state, artifact count, time,
   deadline, and payload all pass the strict browser view model before render.
6. `Operations > Observe` reads exactly four existing supplemental Product
   State providers: `private-workers`, `optional-components`, `model-routes`,
   and `global-resources`. It requests 25 items from each and performs one
   narrow `resources.read?action=host` request. At most five requests run in
   parallel, below the existing first-party client concurrency ceiling of
   eight. Remaining continuation is displayed rather than automatically
   drained or described as a global total.
7. The host action returns only bounded observation truth. Unavailable state is
   explicit. Available state contains observation time, logical CPU count, RAM
   total/available, process count, cumulative disk and network counters, and a
   per-device VRAM-used map when that observation exists. An empty VRAM map
   means live GPU observation is unavailable; it never means the machine has
   zero GPUs. No GPU inventory, temperature, utilization, reservation,
   mutation, or private resource budget is invented.
8. Observe preserves each source's own availability, freshness, completeness,
   validation time, suspension, omission, generation, revision, and item
   identity. Configured-off global resources stay visibly configured off.
   Worker, optional-component, route, broker/lease, and host fields are never
   cross-filled from a donor UI or guessed from process names.
9. `Operations > Investigate` reads the existing sanitized observability log
   plane. It requests at most 50 records, supports one exact optional event-
   type filter, and renders only content-free fields: event ID/type, time,
   level, component, safe correlations, outcome, duration, redaction, and
   truncation truth. It never displays prompt, transcript, media, credential,
   or arbitrary exception content. `Clear view` removes browser display state
   only and never deletes a durable log.
10. `OperationDebugLog.tail` now considers the active log first and then recent
    compressed archives until it fills the requested bounded match count or
    exhausts the retained set. It returns the selected records in chronological
    order and retains the existing 1,000-query, 64-KiB-record, 32-MiB-active-
    file, and eight-archive default ceilings. Rotation, redaction, per-record
    validation, and corruption handling remain log-authority concerns.
11. A dedicated `OperationsClient` owns only finite reads and exact response
    validation. It has no timer, cache authority, retry loop, deduplication
    store, or mutation method. Every caller supplies or inherits a bounded
    timeout and may own an `AbortSignal`. The companion Operations view model
    rejects unknown fields, crossed identity, invalid enums, excessive JSON
    depth/node counts, over-bound messages/logs/events/items, and malformed
    correlation/resource data before rendering.
12. The shell mount boundary accepts a disposable component contract with
    `dispose`, `suspend`, `resume`, and `onProductState` hooks while retaining
    compatibility with the prior function-only disposer. `Work > Active`,
    Inbox, and Observe use route entry plus the existing shared Product State
    pulse while mounted. Investigate reads on route entry and explicit Refresh
    only. Hidden views abort owned finite reads; resume never creates a second
    scheduler. Stale completions are discarded by owned abort/epoch state.
13. Product State replacement no longer remounts every Operations component.
    The active mount receives the existing pulse and decides whether an exact
    read is relevant. This preserves focus, avoids route churn, and ensures the
    whole shell continues to have one recursive, non-overlapping Product State
    scheduler. No Operations route owns a poller.
14. The first-party browser adds only `observability:read`,
    `operations:read`, and `resources:read` for the missing Operations read
    plane. Existing `orchestrators:read` and `product-state:read` scopes are
    reused. It does not gain `logs:read`, `operations:control`,
    `resources:control`, or any donor engine/process scope. Service scope never
    substitutes for exact object permission, including capsule
    `read_content` for Inbox.
15. The donor/control-transfer ledger remains the authority for preservation
    status. Read displays may map to Job Center, Inbox, Observe, or Investigate
    only when their source control and destination contract are explicit. This
    tranche does not declare an entire TQ, Omni, TTS, VME, ComfyUI, or shadow-
    dashboard surface mount-ready, and it does not retire unmapped controls.
    The separate Windows VME build remains out of scope.
16. This tranche continues to use Agent Rocko's one direct Python and one
    public ingress on port 10190. It creates no default venv, second Python,
    public port, donor service, npm product dependency, model, engine, or model
    cache. It performs no model inference, model download, GPU workload,
    ComfyUI render, TTS generation, Omni generation, or VME render.
17. Final qualification uses the real served application, inspects desktop and
    mobile Operations routes, retains expected owned cancellations separately
    from unexpected console/page/request/HTTP failures, proves bounded
    responsive layout and selected-tab visibility, and exercises guarded whole-
    product shutdown with a clean receipt, empty survivors, and closed port
    10190. The persisted evidence described below closes this gate.
18. With the Operations live gate complete, the next UI tranche is
    **Models**: the unified model hub/loading/routing surface with optional
    engines and truthful install/update state. Models may reuse this Operations
    read foundation but may not add a competing scheduler, Python, venv,
    listener, resource owner, or hidden automatic expensive build.

## Consequences

Operators can now inspect exact work, the selected orchestrator mailbox,
bounded worker/component/model-route/resource state, and sanitized structured
logs from one calm AR shell. Remote clients continue to have the same read
capabilities through the authenticated port-10190 API, while in-process AR code
can use the same application services directly. The UI does not have to call
its own public HTTP API internally, and the public API remains available for
Codex, other tools, or remote applications.

The boundary is intentionally conservative. A job set above 100 is not yet
browser-inspectable; supplemental continuation is visible but not followed;
Inbox is capsule-specific rather than a cross-capsule approval directory; the
log page is a 50-record sanitized index rather than full log management; and
host VRAM truth can be unavailable. These are honest bounded gaps, not reasons
to add an unbounded request, scrape a donor page, or infer state.

Controls outside the later narrow cancel and lease-release mappings remain
future work. Each additional control must receive an exact typed command,
permission, idempotency, cancellation, receipt, resource, cleanup, remote-API,
ledger, and browser qualification contract before it can be mounted. Visual
presence alone is never command authority.

## Implementation and qualification checkpoint

The source implementation is centered in the existing application-service
handlers plus `operation_debug_log.py`, the new closed Inbox schema, the
AR-owned browser modules `operations-client.js` and
`operations-view-model.js`, the shell mount lifecycle and route renderers in
`app.js`, the responsive rules in `app.css`, and the allowlisted served assets
in `served_ui.py`.

The latest source checks recorded before final live qualification are:

- focused backend read-plane tests: **30 passed, one environment-dependent
  skip**;
- complete UI Node suite: **81/81 passed**;
- focused served-asset and first-party-session selection: **27 passed**;
- final focused backend/contract/ledger/served regression: **66 passed, one
  environment-dependent skip**;
- JavaScript syntax and targeted Ruff checks: passed in the implementation
  checkpoint.

Real-browser qualification is persisted by
`tests/browser/qualify_operations_core.py` (22,043 bytes; SHA-256
`2cedb0218acab4903635bd37b75afa811f3269e8c784da11eeb0f85b3eb3fe89`).
The evidence record is
`docs/qualification/2026-08-30-operations-core-live.json` (6,714 bytes;
SHA-256
`3c48f6f4e46a6bbd82737d566b7c3014923b21d6788da5e4e5f63262c56e2af4`).
It binds identical source hashes at run start and completion.

The run used direct Python 3.13.11, Playwright 1.58.0, and headless Chromium
145.0.7632.6. Desktop qualification at 1440 by 1000 covered Operations
Overview/Observe/Investigate and Work Active/Inbox. Mobile qualification at
390 by 844 covered Observe, Inbox, and Investigate, including drawer
open/Escape-close behavior and selected-tab visibility. Both layouts had no
horizontal document overflow and exposed no donor command controls. The
unexpected console, page, request, and HTTP failure sets were empty. Expected
owned route/disposal cancellations remain recorded rather than being hidden.

The desktop screenshot is
`docs/qualification/2026-08-30-operations-core-desktop.png` (135,723 bytes;
SHA-256
`eb0278a9f8381fed765c12bf00b68176c03d592f9e605aad1e3ca2795c80631f`).
The mobile screenshot is
`docs/qualification/2026-08-30-operations-core-mobile.png` (57,857 bytes;
SHA-256
`5a9b39b6bcc35c409aeff4001535dfaa8e19b6880b4fa206df68d4f3182ce55d`).
Whole-product Stop returned
`shutdown-operations-live-qualification`, canonical receipt SHA-256
`aaa5a0444075fae23beffed19454e71deef48a2ba73d9fd80a50dbccb9d65a5a`,
`clean: true`, empty survivor and cgroup-survivor arrays, and then closed port
10190. A post-run process check found zero matching qualification Python
processes.
