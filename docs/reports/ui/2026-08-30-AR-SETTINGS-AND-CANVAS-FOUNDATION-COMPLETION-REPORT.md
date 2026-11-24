# Agent Rocko Settings and Canvas foundation completion

Date: 2026-08-30

Status: source-complete and qualified for the defined backend slice; browser
cutover and keyed workspace client remain pending

## Outcome

Agent Rocko now owns durable, frontend-neutral Settings and Canvas authorities.
Both are composed into the existing application-service registry and single
public ingress on port 10190. They add no Python environment, daemon, listener,
model, GPU dependency, donor process, or copied donor state.

This closes the Settings and Canvas backend prerequisites identified after the
product-state convergence audit. It does not claim that the browser shell has
been cut over, that a visual Canvas renderer exists, or that any specialist
donor UI has been mounted.

## Durable Settings

`SettingsAuthority` stores revisioned scope documents in
`<state-root>/settings/settings.sqlite3`. The initial code-owned catalog is
deliberately limited to Welcome visibility, theme, density, and motion. Scope
precedence is explicit; reads return effective values, provenance, definition
drift, and bounded keyset/event pages. Writes use compare-and-swap revisions,
exact actor-bound idempotency, bounded atomic set/delete changes, dry-run, and
restart-effect reporting.

Unknown settings, unsupported scopes, invalid values, schema drift, and raw
secret definitions or values fail closed. The one-time browser migration accepts
only the four known legacy preference keys. Storage has hard caps for scope
documents, command receipts, events, pages, changes, search text, and response
bytes. Scope-private retention watermarks prevent activity in one scope from
leaking through another scope's resync behavior.

## Durable Canvas

`CanvasAuthority` stores normalized, revisioned workspaces in
`<state-root>/canvases/canvases.sqlite3`. Every Canvas belongs to one capsule and
session, with optional operation and project identity. It stores bounded layout
and references only: artifact, document, URL, and small-note nodes plus edges,
groups, viewport, labels, and presentation metadata. Artifact bytes,
conversations, logs, projects, model state, and worker state stay in their
existing authorities.

Create, apply/rename, and lifecycle transitions use exact command identity,
revision, and opaque change-token checks. Exact retries are durable. Directory
pages authorize every returned row. Event catch-up is generation-aware and
returns an explicit resync instead of partial history when the cursor is stale,
from another process generation, or ahead of current state. Implicit edge/group
changes caused by node removal are represented; bounded truncation is explicit
and requires a fresh snapshot.

Artifact nodes hold `owner_kind=canvas` references in the shared product
artifact store. A bounded durable outbox makes cross-database publication and
removal recoverable. Publication and reconciliation share one lock order, exact
retry completes transient removals, and startup drains the bounded outbox with
a no-progress guard. Canvas, event, command, prepared-command, outbox, node,
edge, group, membership, response, and deleted-tombstone growth are all capped.
Rename and viewport-only commands are constant-work metadata updates.

## Production and remote integration

The production `serve` composition constructs both authorities from AR's one
state root and registers:

- `settings.read` and `settings.manage`;
- `canvases.read` and `canvases.manage`.

The same capabilities are available to direct callers and authenticated remote
clients through the shared application-service boundary. Generated OpenAPI,
API manifest, public JSON Schemas, typed query coercion, examples, and error
mapping include both domains. Canvas authorization maps live orchestrator
visibility grants onto capsule, operation, and project ownership. Settings
authorizes only the initial app/user scopes.

The first-party browser scope set intentionally remains unchanged. It does not
receive Settings or Canvas privileges until the separately announced browser
cutover can migrate state, install bounded clients, and remove compatibility
state as one tested operation.

## Robustness and performance properties

- SQLite paths reject symlinks and non-regular files; schema versions, exact
  columns/indexes, integrity, and foreign keys are checked at startup.
- State directories and databases are private on Linux; transactions use full
  durability and bounded busy waits.
- Public integer cursors and revisions stop at SQLite's signed 64-bit limit,
  preventing oversized query values from surfacing as storage exceptions.
- Hot rename/viewport changes do not rewrite child tables. Record-changing
  commands validate a complete but strictly bounded candidate.
- No polling loop, unbounded cache, background thread, extra scheduler, or
  duplicated lifecycle owner was introduced.
- Fatal process exceptions and `MemoryError` are not converted into ordinary
  request failures.

## Verification

The final root integration gate passed 214 tests covering Settings, Canvas,
application services, HTTP query coercion, generated API contracts, product
artifacts and lineage, first-party session/server behavior, served-shell
contracts, and production CLI composition. Focused totals include 14 Settings
tests and 16 Canvas tests. The Canvas owner also passed a 92-test
Canvas/API/catalog/artifact regression selection. An independent review reran
30 Settings/Canvas authority, service, schema, and concurrency tests and found
no concrete backend blocker.

Ruff lint, Ruff format verification, and source bytecode compilation pass on
the touched production and test modules. No GPU/model, Playwright/browser,
donor UI, second Python, venv, extra port, or portable-image rebuild was used
for this storage-and-service qualification.

## Remaining boundary and next operation

The next work is a separately announced browser/UI operation:

1. add a disposable selector-based `ProductStateClient` over the existing
   first-party application client;
2. add bounded Settings and Canvas clients plus the least-privilege scopes;
3. perform the explicit four-key local-preference migration;
4. implement a keyed workspace lifecycle by capsule/session/operation/project,
   with coalesced Canvas writes, resync, hidden-view suspension, and deterministic
   listener/request/timer disposal;
5. qualify the real served shell with AR-owned Playwright automation before
   mounting specialist TTS, Omni, Comfy, or VME controls.

Tell the user immediately before beginning that browser/UI operation. The
Playwright note is advance authorization, not evidence that visual testing has
already happened.
