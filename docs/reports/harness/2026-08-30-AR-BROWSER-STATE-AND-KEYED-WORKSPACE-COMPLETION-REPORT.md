# Agent Rocko browser state and keyed workspace completion

Date: 2026-08-30

Status: source-complete and browser-qualified for the shared UI-state and
per-orchestrator Canvas foundation; specialist donor controls remain unmounted

## Outcome

Agent Rocko's first-party shell now consumes the durable Product State,
Settings, orchestrator, and Canvas application services through the existing
listener on port 10190. It no longer runs the legacy independent shell pollers
or treats four local-storage preferences as product truth. Master Rocko and
each authorized sub-orchestrator resolve their exact durable session and their
own independently persisted Canvas.

This tranche adds no donor framework, npm runtime dependency, Python
environment, venv, daemon, public port, model, or GPU requirement. TTS, Omni,
ComfyUI, VME, and the six shadow-dashboard controls are not mounted by this
completion claim.

The work resumed after a host power outage. The outage was external to the
build and was not investigated, per the user's direction. The prior source and
isolated qualification state were recovered and verified before continuation.

## Browser application boundary

The shell uses one `FirstPartyApplicationClient` for session bootstrap and
application-service invocation. Product State, Settings, orchestrator detail,
Canvas, polling, and keyed workspace lifetime are separate small AR-owned ES
modules under `src/agent_rocko/ui/`; they do not recreate donor controllers or
introduce another frontend store authority.

The first-party session has only the additional scopes used here:

- `product-state:read`;
- `settings:read` and `settings:manage`;
- `orchestrators:read`;
- `canvases:read` and `canvases:manage`.

It retains its prior capability and system scopes. It has no orchestrator
mutation, engine-management, model-load, creative-operation, or arbitrary
artifact scope in this tranche.

## Product State client

`ProductStateClient` retains one bounded replacement snapshot and targets only
the privacy-reduced `orchestrator-graph` supplemental provider needed by the
shell. It uses one recursive-timeout scheduler, one in-flight request,
bounded backoff/jitter, stale-completion epochs, selector subscriptions,
hidden-view suspension, and an explicit finite-SSE-to-JSON fallback. Routes and
dashboards do not own polling timers.

The shared application client parses finite SSE incrementally. Fragmented
UTF-8, fragmented lines, per-event bytes, total bytes, event count, sequence,
and terminal receipt are bounded and validated while reading. Finite-stream
reader cancellation is recorded as expected browser lifecycle cancellation;
it is not mislabeled as a persistent push connection or hidden as an
unqualified network success.

A retained snapshot never masks a failed replacement read. The UI reports the
failure and last-snapshot retention, reports recovery while the next read is
pending, and clears the error only after a successful replacement. Routine
no-change polling does not churn the live region, rerender the workspace, or
drop focused controls. The Home timestamp is updated in place.

## Durable Settings cutover

`SettingsClient` reads and writes the authoritative user scope with revision
checks, serialized bounded mutations, stable retry identity, and reread after
conflict or uncertain completion. Coalesced reads cannot discard a caller's
rerender request, and mutation epochs prevent a pre-mutation read from
overwriting newer state.

The four historical device-local keys are migrated only when the durable user
scope is still at revision zero:

- `agent-rocko.show-welcome`;
- `agent-rocko.theme`;
- `agent-rocko.density`;
- `agent-rocko.motion`.

Existing durable state wins. Invalid legacy values remain recoverable. Local
keys are removed only after verified migration or confirmed durable
precedence. No migration marker is created. Settings General and Appearance
show explicit retry state and remain recoverable after an initial read failure.

## Exact orchestrator and Canvas workspaces

`OrchestratorClient` resolves the canonical session returned by
`orchestrators.read?action=capsule`. It never derives a session from the
capsule ID and never substitutes the ephemeral `first-party-ui:*`
authentication session.

`WorkspaceRegistry` keys each workspace by canonical JSON containing:

- capsule ID;
- exact orchestrator session ID;
- nullable exact operation ID;
- nullable exact project ID.

Canvas directory, requested-Canvas, and snapshot results must match all four
fields. Default creation is lazy and uses a deterministic SHA-256 command ID
over the canonical key plus deleted-tombstone epoch. The registry is bounded
to 256 lightweight handles and four hot controllers. Clean least-recently-used
controllers may be disposed; dirty or in-flight controllers remain pinned and
capacity failure is explicit. Eviction and disposal never archive or delete
durable Canvas state.

Canvas change pages are invalidation hints. Generation mismatch, cursor gaps,
future cursors, truncation, `has_more`, and explicit resync all trigger one
fresh bounded snapshot. Browser mutations serialize and use refreshed revision
and change-token state. Stale selection/synchronization completions are rejected
by global and per-handle epochs. A failed switch leaves the prior active
workspace intact and leaks no hot handle.

External Canvas capsule/session/operation/project identities now share the
256-character product identity bound. Canvas-local, node, edge, group, and
command identifiers retain their smaller local bounds. Runtime validation,
public schemas, generated OpenAPI, and the API manifest agree; the generated
canonical OpenAPI JSON payload is 88,410 bytes with SHA-256
`80c151efc5b9a7c0a64b42c6c7c3db5ab7b2e1cd91e4a57de611e7d3369cf740`.
The generated file deliberately adds one terminal LF for a physical size of
88,411 bytes and file-byte SHA-256
`30ad87ed6ede0c5d6031084186a6499c17c6f236b23a9106df7c0e500ac9fc80`;
the manifest describes the canonical JSON payload, not that formatting byte.

## Visibility authority

First-party principals map to the durable logical grantee `user/user`. The
master capsule retains its explicit bootstrap grant. Child capsules do not
inherit that grant and the browser cannot self-grant because it deliberately
lacks `orchestrators:manage`.

An authorized creation workflow must explicitly grant the user or capsule that
may open a child's Canvas. The exact least-privilege Canvas grant is
`read_content` plus `publish_content` on that child capsule. Blanket inheritance
or automatic grants inside the current identity-free create handler would
overexpose delegated/private capsules, so none was added. A future creator-
explicit atomic initial-grant contract may be considered separately.

## Shell lifecycle and accessibility

The connected Canvas foundation is mounted inside Chat and makes its current
boundary explicit: it shows exact owner/session/scope/revision/lifecycle state,
while the visual editor and donor controls remain unmounted. Reserved routes
are labeled as planned rather than live.

The shell now preserves focus across meaningful rerenders, does no work for a
same-hash tab selection, and restores tab focus after route replacement. On
mobile, a closed drawer is `inert` and `aria-hidden`; opening focuses its first
navigation control; forward and reverse Tab wrap inside the toggle/drawer
controls; Escape closes it and restores toggle focus. Daylight contrast exceeds
4.5:1 for the audited text/action pairs, recurring entry animation is opt-in,
and the compact mobile Stop control has a fixed 34-pixel layout, a readable
10-pixel visible label, and an unchanged accessible name. Mobile toasts clear
the open drawer footer instead of obscuring its status text.

Whole-product Stop uses the existing coordinated shutdown authority. Browser-
only hosts no longer report a shell-close limitation as a failed server
shutdown. Normal socket/TLS disconnects during the final HTTP flush are closed
quietly only for `BrokenPipeError`, `ConnectionAbortedError`,
`ConnectionResetError`, and `ssl.SSLEOFError`; unrelated application failures
still propagate.

## Real-browser qualification

The installed in-app browser connector could not initialize because its
runtime rejected the required `node:process` import. It was not retried in a
loop. The approved fallback used installed Python Playwright 1.58.0 with its
bundled Chromium against the real production `serve` command on port 10190.
Playwright remains development/qualification tooling and is not a shipped UI
dependency.

Qualification used isolated state with optional engines, the model harness,
and global resource broker disabled; no GPU or model was needed. An authorized
remote seeder created `browser-child` and its explicit two-permission Canvas
grant. The browser then performed the following against real elements and
requests:

- revision-zero legacy preference migration and verified local cleanup;
- durable change to Rocko Mono and restoration of the Welcome tab;
- master and child orchestrator switching with distinct canonical sessions and
  distinct Canvases;
- same-tab no-op, unchanged-refresh focus retention, route churn, heap check,
  hidden/resume collection, and single-flight request measurement;
- screenshot, zero unexpected console/page/request/HTTP errors, and UI Stop;
- restart from the exact same durable state in a fresh browser/server process
  with a distinct distro-instance identity, durable preference verification,
  exact Canvas token/session verification, 390 x 844 drawer keyboard/
  accessibility checks, screenshot, and a distinct fresh clean UI Stop receipt.

Phase one recorded `maximum_product_state_concurrency=1`, one immediate
Product State request on visible resume, zero Canvas requests for a same-tab
click, and empty unexpected-error sets. Its six-cycle Chromium
`usedJSHeapSize` smoke moved from 4,866,472 to 4,239,013 bytes, a decrease of
627,459 bytes. That is a bounded smoke observation only, not leak or soak proof.
Phase two preserved:

- master session `capsule-rocko`, Canvas
  `canvas-927cdf839e087c26c4a472bc5b7728f8`, and rendered 12-character change-token
  prefix `XNwAhhK73rJb`;
- child session `capsule-browser-child`, Canvas
  `canvas-fb8843230fc143f68339d72b6dc9261d`, and rendered 12-character
  change-token prefix `2XWtTpCvmxvp`;
- durable Mono theme and visible Welcome preference;
- all mobile drawer focus/inert/wrap assertions.

The evidence retains both full 43-character tokens and every durable Canvas
field. All durable fields match across restart; only the process-scoped Canvas
generation changes, as required.

Expected `net::ERR_ABORTED` records are limited to owned finite-stream or stale
first-party read cancellation and are retained in the JSON evidence. Every
other request failure remains a qualification failure.

Evidence:

- `docs/qualification/2026-08-30-browser-state-and-keyed-workspaces-phase1.json`;
- `docs/qualification/2026-08-30-browser-state-and-keyed-workspaces-phase2.json`;
- `docs/qualification/2026-08-30-browser-state-and-keyed-workspaces-desktop.png`;
- `docs/qualification/2026-08-30-browser-state-and-keyed-workspaces-mobile.png`;
- persisted replay scripts `tests/browser/qualify_browser_state_phase1.py` and
  `tests/browser/qualify_browser_state_phase2.py`, with the exact isolated replay
  procedure in `tests/browser/README.md`.

The two JSON records bind the qualification-script hashes and all 11 served
runtime source files at start and completion, including `poll-scheduler.js` and
`served_ui.py`. The files were unchanged during both phases, agree with the
current tree and each other, and phase two links the exact phase-one evidence
SHA-256. Screenshot SHA-256 values are respectively
`24368e8c6daaec0fab2517c7f4d91579f76f368b1a9d90cad4f079679b78f402`
and `6a5e49d5c2bedf896ed37b483292b0ad2fbeb78de9783072a0010248d30df791`.

Both shutdown records completed after their own phase began, use distinct
distro and shutdown identities, and retain canonical receipt hashes
`a57fb845a92aab817c1a4d92062d0577380df19f6f443a1307a41e0cd91ceeb9`
and `375eb4dbd6eeb31e145d83e28221cb097b6934a030bc5319a76ae2a100479470`.
Both exact survivor and cgroup-survivor arrays are empty, both counts are zero,
both listeners closed, and port 10190 was free after qualification.

The successful browser path covers real migration, save, focus, refresh, and
restart behavior. Settings uncertain-transport retry and Product State retained-
error/recovery behavior are covered by deterministic client/unit and static
integration tests; the browser run did not manufacture network faults and does
not claim dynamic fault injection for those two paths.

## Automated verification

- all UI module syntax checks pass;
- all browser-client Node tests pass: 49/49;
- the full served-UI Python suite passes: 42/42;
- served-UI plus portable-contract assertions pass: 59/59;
- the final focused current-tree regression gate passes: 89/89 with no skips;
- the API-contract generator/manifest suite passes: 6/6, including canonical
  OpenAPI payload generation and manifest validation;
- focused normal-disconnect tests pass and unrelated runtime errors propagate;
- Ruff lint and source bytecode compilation pass on the touched Python scope;
- generated contracts and the portable shell/static assertions pass in the
  focused integration selections.

No local model, GPU kernel, donor engine, external provider, or expensive
download was used because none is on the execution path qualified here.

## Qualification attempts and corrections

Earlier isolated runs exposed qualification-harness mistakes rather than
concealed product failures: waiting for visual state before durable migration
cleanup, a Playwright argument-form error, a CSP expression-form error, an
ambiguous Welcome selector, the missing explicit child visibility grant, the
old Product State path spelling, and failure to classify owned finite-stream/
stale-read cancellation. Each was diagnosed, corrected narrowly, and rerun
from clean isolated state where migration evidence required it.

The final resumed qualification also corrected four evidence/replay defects:
the supplemental API check now resumes the first-party session and keeps its
CSRF value only in memory; `poll-scheduler.js` is included in the source hash
set; phase two uses a new distro-instance identity so it cannot replay phase
one's idempotent shutdown receipt; and screenshots/JSON are staged until the
attempt passes. No attempt artifacts remain.

The real shell exposed bounded client disconnect trace noise during final
response flush and two mobile polish defects: the Stop label sizing and toast
overlap with the drawer footer. All were fixed and requalified. No qualification
state was promoted into the product and no pre-existing workspace data was
deleted.

## Remaining boundary and next operation

The shared browser foundation is ready to receive one specialist UI vertical
slice. The next operation must be announced to the user before it begins and
must transfer one exact, round-tripped donor workflow through AR's existing
application-service authority. It may not copy a donor controller, start a
donor public port, add another browser store, or claim the remaining TTS, Omni,
ComfyUI, VME, or shadow-dashboard surfaces are already live.

The current generic Canvas client serializes bounded document commands. Pointer,
layout, and viewport gesture coalescing, user-visible conflict drafts, and the
specialist visual editor remain part of that later control-transfer work and
are not claimed complete here.

The donor UI transfer order and first vertical slice should be reviewed against
ADR 0049 and the four donor UI audits before implementation. GPU/model testing
remains authorized when a chosen workflow actually reaches that gate.
