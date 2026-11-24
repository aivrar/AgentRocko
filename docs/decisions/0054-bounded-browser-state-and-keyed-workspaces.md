# ADR 0054: Bounded browser state and keyed orchestrator workspaces

Date: 2026-08-30

Status: implemented and browser-qualified for the defined foundation slice

## Context

Agent Rocko's first unified shell established the navigation and mount slots,
but it still read the legacy loopback projections on independent timers and
kept four appearance preferences only in browser storage. The durable Product
State, Settings, Canvas, and orchestrator authorities now exist behind the one
application-service ingress on port 10190. The browser must consume those
authorities without recreating the four donor controllers, manufacturing a
global Canvas, multiplying pollers, or treating UI state as product truth.

Each durable master or sub-orchestrator needs its own workspace. Canvas requires
the exact orchestrator session identity; the first-party browser's ephemeral
authentication session and a name derived from a capsule ID are both invalid
substitutes. Route changes, hidden tabs, detached views, and shutdown must also
release browser-owned work without cancelling durable server work.

## Decision

1. The shell uses one `FirstPartyApplicationClient` and AR-owned browser modules
   for Product State, Settings, Canvas, orchestrator detail, scheduling, and
   workspace lifetime. No donor framework, npm runtime dependency, additional
   public listener, Python environment, process, or API authority is added.
2. Product State is a bounded replacement snapshot, never a browser-owned
   transition store. Its finite SSE response may deliver one snapshot, but it
   is not described as a persistent push channel. One shared recursive-timeout
   scheduler provides ongoing freshness with single-flight reads, bounded
   backoff and jitter, stale-completion epochs, selector subscriptions, and a
   JSON fallback. No route or dashboard owns a polling interval.
3. The browser reads only small explicit Product State pages and retains one
   replacement snapshot. Operation, artifact, and supplemental provider
   watermarks remain independent. The client never fabricates one global
   cursor, silently drains every page, or merges missing provider data from an
   older snapshot.
4. Settings becomes the authority for `general.show_welcome`,
   `appearance.theme`, `appearance.density`, and `appearance.motion`. The four
   historical local-storage keys may provide provisional first paint. They are
   migrated in one exact optimistic command only when the durable user scope is
   still at revision zero, with one retry identity retained across an uncertain
   transport outcome. Existing durable state wins; conflicts are reread rather
   than overwritten. Legacy values are removed only after success or confirmed
   durable precedence.
5. A browser workspace key is canonical JSON containing schema version,
   `capsule_id`, exact `capsule.session.session_id`, and nullable exact
   `operation_id` and `project_id`. The session comes from
   `orchestrators.read?action=capsule`; it is never derived and never uses the
   `ui-*` authentication session. Capsule summaries and revisions come from the
   privacy-reduced `orchestrator-graph` Product State provider.
6. Canvas selection is exact to all four workspace fields. A requested Canvas
   must match them; otherwise the registry chooses the remembered active
   Canvas, newest active Canvas, then newest archived read-only Canvas. It
   lazily creates a default only when Canvas is opened. Concurrent windows use
   a deterministic create command identity derived with SHA-256 from the
   canonical key plus its deleted-tombstone epoch, so backend idempotency
   collapses the race without a distributed browser lock.
7. The registry is bounded to 256 lightweight handles and four hot controllers.
   Only the selected Canvas synchronizes. Clean least-recently-used controllers
   may be disposed; dirty or in-flight controllers remain pinned, and capacity
   failure is reported honestly. Eviction never archives or deletes a Canvas,
   cancels an operation, or unloads an engine.
8. Canvas events are invalidation hints, not replacement values. Any event,
   truncated change list, retained-history gap, future cursor, generation
   mismatch, `has_more`, or `resync_required` produces one fresh bounded
   snapshot. Every completion checks its controller epoch and validates the
   exact workspace identity before publication.
9. Browser writes are serialized per Canvas. Pointer motion remains local and
   animation-frame coalesced; layout commits at gesture completion; viewport
   writes use one trailing coalesced flush. A CAS conflict permits at most one
   explicit snapshot reread and safe field-specific rebase. Structural or
   content conflicts remain bounded drafts for the user and are never silently
   merged or blind-retried.
10. Route renderers have an explicit mount/dispose lifetime. Suspension aborts
    owned reads, cancels timers and animation frames, removes listeners and
    observers, pauses media, revokes owned object URLs, and releases render
    references. It does not cancel durable work. Final page exit and confirmed
    whole-product Stop dispose the shell clients; BFCache hide/show suspends and
    resumes them without multiplying resources.
11. The first-party browser receives only the additional scopes used by this
    foundation: `product-state:read`, `settings:read`, `settings:manage`,
    `orchestrators:read`, `canvases:read`, and `canvases:manage`, alongside its
    existing capability/system scopes. It receives no orchestrator mutation,
    donor-engine, model-load, or creator-operation scope in this cutover.
12. External Canvas scope identities must accept the shared product identity
    bound used by orchestrator/session/operation/project authorities. Canvas,
    node, edge, group, and command IDs retain their smaller local bounds. The
    schemas and generated API contract distinguish those categories.
13. Playwright is the real browser qualification layer for the shell. The test
    launches the served application on the stable port 10190, operates actual
    elements, inspects request/resource behavior, reloads and switches
    workspaces, and captures screenshots when visual review is material.
    Headless Chromium was launch-checked in the development environment before
    this cutover. Playwright is test tooling, not a shipped UI dependency.
14. This tranche mounts only the shared browser-state and keyed-workspace
    foundation. TTS, Omni, ComfyUI, VME, and the six shadow-dashboard controls
    remain behind their control-transfer and qualification gates.

## Consequences

The UI can remain visually calm while reading the same durable authorities as
remote clients. Browser state is small, replaceable, and explicitly disposed;
server operations survive view closure. Master Rocko and every sub-orchestrator
can resolve an independent durable Canvas without confusing authentication,
orchestration, project, and operation sessions.

Product State freshness remains polling-backed because its SSE contract is
deliberately finite. That limitation is stated honestly and contained in one
scheduler. A future persistent delivery log would require a separate authority
and decision rather than an unbounded browser workaround.

The donor UI transfer remains a later operation. It will consume this
foundation rather than bring its own timers, ports, stores, or lifecycle.

## Implementation and qualification

The decision is implemented in the first-party shell and the AR-owned modules
`application-client.js`, `poll-scheduler.js`, `product-state-client.js`,
`settings-client.js`, `orchestrator-client.js`, `canvas-client.js`, and
`workspace-registry.js`. The production first-party session exposes the exact
additional read/manage scopes listed above. External Canvas scope identities,
their public schemas, and generated API contracts share the 256-character
product identity bound; Canvas-local identifiers retain their smaller bound.

Child Canvas access remains an explicit visibility decision. The first-party
principal maps to `user/user`; a child capsule needs an exact capsule-scoped
grant containing `read_content` and `publish_content`. The browser cannot
self-grant and grants are not inherited from Rocko. No blanket or hidden child
auto-grant was introduced.

The final module suite passes 49 Node tests, the served-UI suite passes 42
Python tests, served-UI plus portable-contract assertions pass 59 tests, and the
final focused current-tree gate passes 89 tests with no skips. Ruff lint and
bytecode compilation pass on the touched Python scope. Real production-browser
qualification used Python Playwright 1.58.0 and bundled Chromium after the
in-app connector failed to initialize. Playwright confirmed migration, durable
Settings, exact master/child sessions and Canvases, single-flight Product State
refresh, same-tab stability, focus, bounded route churn, suspension/resume,
restart persistence in a new server/distro process identity, mobile drawer
keyboard/inert behavior, screenshots, and two distinct clean whole-product Stop
receipts. The exact hash-bound machine-readable evidence and screenshots are
under `docs/qualification/` with the prefix
`2026-08-30-browser-state-and-keyed-workspaces`; the persisted replay scripts
and isolated procedure are under `tests/browser/`.

The evidence hashes the qualification script and all 11 served runtime source
files at phase start and completion, links phase two to the exact phase-one
record, retains full Canvas IDs/tokens, and records canonical shutdown-receipt
hashes plus exact zero survivor arrays. The generated API manifest's OpenAPI
digest covers the 88,410-byte canonical JSON payload; the stored file adds one
terminal LF and therefore has a different whole-file digest by design.

Normal finite-stream/stale-read cancellation is recorded explicitly. Expected
socket/TLS disconnects during the final HTTP flush close quietly without
hiding unrelated application failures. The completion boundary and
qualification-attempt ledger are recorded in
`docs/reports/harness/2026-08-30-AR-BROWSER-STATE-AND-KEYED-WORKSPACE-COMPLETION-REPORT.md`.

Decision 9 is implemented here only at the generic serialized, bounded Canvas
document-mutation layer. Pointer/layout/viewport gesture coalescing, bounded
conflict-draft presentation, and the specialist visual editor require the later
donor/control-transfer slice described by Decision 14. Their absence is not a
failure of the connected Canvas foundation and is not claimed complete.

## 2026-08-30 clarification

Decision 13 classifies the Playwright runner used to qualify this UI tranche
as test tooling rather than a mandatory UI runtime dependency. It must not be
read as rejecting Playwright/browser automation as an Agent Rocko product
capability. The product is also intended to provide optional, Rocko-callable
browser automation through the canonical mediated-tool, resource, artifact,
logging, cancellation, and process-lifecycle authorities. That separate
product binding was not implemented by ADR 0054 and remains an explicit
transfer requirement.
