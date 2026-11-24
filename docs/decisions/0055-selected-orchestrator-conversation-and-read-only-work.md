# ADR 0055: Selected-orchestrator Conversation and read-only Work baseline

Date: 2026-08-30

Status: implemented and real-browser-qualified for the defined source slice

## Context

Agent Rocko already had a durable orchestrator graph, one canonical model
harness, capsule-owned sessions, Product State, the first-party browser session,
and keyed Canvas workspaces. The unified shell still needed the first useful
selected-orchestrator conversation and a calm way to inspect current work. That
cutover could not copy TQ's singleton chat controller, duplicate its embedded
and fullscreen DOM trees, create a browser-owned transcript, expose broad
history search, invent portfolio-wide counts from one Product State page, or
make navigation behave like cancellation.

The backend also needed to remain safe when a turn is stopped before mailbox
setup completes, unrelated graph commands race a long model call, an effectful
tool turn pauses while retaining an H2 lease, model output approaches durable
event limits, or a transcript read overlaps an append. These are authority and
lifecycle concerns, not visual polish.

## Decision

1. `Chat > Chat` mounts one AR-owned Conversation component for the selected
   durable `master_orchestrator` or `sub_orchestrator`. It does not create a
   hidden agent, donor chat process, second transcript store, or alternate
   orchestration authority.
2. The canonical transcript is the capsule session's hash-linked H1 event
   stream. `orchestrators.read` exposes it through
   `GET /api/v1/orchestrators?action=transcript&capsule_id=...` to authenticated
   remote clients and through the corresponding `/api/ui/v1/orchestrators`
   projection to the first-party browser. The action returns chronological
   pages of 1 through 100 turns with exact capsule/session identity, stream
   sequence/head hash, older/newer cursors, and typed accepted, unresolved,
   waiting-approval, completed, cancelled, or failed state. It is a direct
   bounded projection, not `history.read`, archive search, or browser truth.
3. Conversation ownership is keyed by canonical JSON containing schema version,
   exact capsule ID, and the exact canonical session ID returned by
   `orchestrators.read?action=capsule`; operation and project are null in this
   baseline. The browser never substitutes its ephemeral UI authentication
   session or derives a session from a capsule name. It retains at most 256
   lightweight conversation handles, four hot handles, and 200 displayed
   messages including a live user/assistant pair.
4. The first-party session receives `orchestrators:read` and
   `orchestrators:chat`, but capability scope alone is insufficient. Transcript
   access requires `read_content` on the exact capsule. Send, Stop, and approval
   mutations require `publish_content`. A first-party principal maps to the
   durable logical grantee `user/user`; the master has its explicit bootstrap
   grant, while a child needs an explicit capsule-scoped grant for
   `read_content` and `publish_content`. `system` and the exact
   `capsule/<capsule_id>` principal are intrinsically allowed. A bare principal
   string equal to a capsule ID is not self-authorization, and child grants are
   not inherited.
5. Send uses `orchestrators.chat action=send` with one exact request identity.
   The payload's `stream` boolean must match the selected immediate or streaming
   application-service transport. Prompts and canonical assistant content are
   limited to 49,152 UTF-8 bytes. Each complete harness event payload is
   preflighted against the 65,536-byte H1 event limit before commit. Provider
   results must be a `ModelExecutionResult` carrying the exact request ID;
   invalid, crossed, or oversized results become durable failures instead of
   partial success.
6. The browser's incremental SSE reader permits at most 65,536 events, 8 MiB
   total response bytes, and 2 MiB for one framed event, with a 15-minute chat
   timeout. It rejects sequence gaps, malformed terminal receipts, crossed
   capsule/session/request identity, and content beyond the 49,152-byte
   canonical bound. A live draft is app-owned display state only. Completion or
   transport ambiguity is always reconciled against the canonical transcript;
   an ambiguous POST is never replayed automatically.
7. Stop is an explicit exact-turn action. For an active turn, the browser posts
   `orchestrators.chat action=cancel` before aborting its owned stream and then
   reconciles canonical truth. The same action durably closes an
   approval-paused or restart-orphaned turn. The server registers the active
   cancellation signal before mailbox setup, so an immediate Stop cannot slip
   through to the provider. A Conversation route unmount only unsubscribes the
   view; route and selected-orchestrator switching do not invoke cancellation
   or terminate an active handle. Final browser-foundation disposal may abort
   owned transport for cleanup, but it is not presented as the user's exact
   Stop command.
8. Chat mailbox setup and terminal bookkeeping use bounded optimistic retries
   against current graph and mailbox revisions. A long model turn therefore
   survives unrelated graph mutation, and stale pre-inference revisions cannot
   erase already durable completion or cancellation truth.
9. Effectful mediated chat remains on the existing H2 resource and tool
   authorities. Approval-paused work retains its exact lease and sealed
   invocation. Setup failure, composition failure, normal completion, durable
   failure, terminal graph-update failure, and explicit cancellation all
   attempt fenced lease release. Cleanup failure cannot suppress the primary
   model/tool result, and a failed reconstruction cannot prevent durable chat
   cancellation.
10. Harness event-store reads that need multiple SQL statements hold one
    deferred SQLite read transaction. Stream pages and sparse event-type pages
    verify selected hash-chain links. A general correlation read fails closed
    above 10,000 events; Chat uses a narrower 256-event correlation bound and a
    10,000-event transcript scan bound. Transcript candidate collection uses a
    set plus ordered list rather than quadratic duplicate searches.
11. `Work > Active` is a read-only projection of one bounded, lexicographically
    ordered Product State operation page. It validates operation identity,
    authority, revision, state, phase, health, freshness, completeness, item
    watermarks, omissions, and continuation. Its counts are labeled as
    page-only. It deliberately omits mutation controls, progress percentages,
    receipts, resource requests, and job detail.
12. `Work > Orchestrators` reads the targeted `orchestrator-graph` supplemental
    provider, keeps only validated master and sub-orchestrator summaries, and
    renders a deterministic loaded-parent hierarchy. The browser holds at most
    256 capsules and follows at most three 99-item continuation pages after the
    initial 25-item Product State page. Missing parents and remaining pages are
    reported; no global total or relationship is invented.
13. The UI control-transfer ledger marks TQ's `chat-agent-workspace` surface
    `implemented` with seven exact and seven qualified mappings: transcript,
    prompt, send, Stop, Canvas, orchestrator hierarchy, and operation list. The
    donor inventory contains 74 primary controls, so the entire surface remains
    `mount_ready: false`. Duplicate embedded/fullscreen controls are retired
    only for the transferred Conversation behavior; unmapped donor controls are
    not silently claimed.
14. This tranche adds no donor framework, npm runtime dependency, model, GPU
    requirement, Python interpreter, venv, daemon, public listener, or product
    port. It continues to use Agent Rocko's one direct Python and shared ingress
    on port 10190. It does not rebuild the portable Linux image.
15. The persisted Playwright replay at
    `tests/browser/qualify_conversation_work_slice.py` is the real-browser
    qualification gate. It passed against two real production `serve`
    lifecycles on port 10190, fresh isolated state, and one deterministic
    private loopback provider. The evidence JSON and desktop/mobile screenshots
    are the three `2026-08-30-conversation-and-read-only-work-*` records under
    `docs/qualification/`. They bind the final script and relevant source
    hashes, record all expected owned finite-stream/stale-read cancellations,
    and contain zero unexpected console, page, request, or HTTP errors.
16. The next UI slice is Operations core. Models, engine installation, and
    creator controls remain later slices and do not move ahead of the truthful
    Operations control/read foundation.

## Consequences

The first-party UI and authorized remote clients now use the same capsule,
session, transcript, chat, cancellation, Product State, resource, and object-
permission authorities. Navigation stays cheap, conversations remain attached
to their exact owner, and Work can be useful without becoming another command
plane or pretending a bounded page is global truth.

The explicit limits are visible tradeoffs. A browser retains only the newest
200 messages, transcript pages are bounded, oversized correlations fail closed,
and a concurrent `has_newer` result may require the visible Refresh action. A
full process restart cannot reattach to an in-flight SSE transport; reopening
hydrates canonical terminal or unresolved truth and never silently replays the
prompt.

This baseline displays waiting-approval state and permits Stop, but it does not
execute approval from the browser. Route selection, profiles, attachments,
tools, peers, memory, artifacts, session management, managed-operation writes,
and the remaining donor control pairs still require exact transfer records and
qualification.

## Implementation and qualification

The implementation is centered in `orchestrator_fabric.py`,
`orchestrator_application_services.py`, `model_harness_runtime.py`,
`harness_event_store.py`, `application_service_http.py`'s existing transport
boundary, and the AR-owned UI modules `application-client.js`,
`conversation-client.js`, `product-state-client.js`, `work-view-model.js`, and
`app.js`. The public transcript schema is
`contracts/product/orchestrator-chat-transcript.schema.json`; generated OpenAPI
and examples expose the same capability and route.

The current combined backend/integration gate passes 180 tests with one skip
because Windows symlink creation is unavailable. The complete UI Node suite
passes 67 tests; the focused Conversation, SSE, Product State, and Work subset
passes 30. These gates cover identity/security, active and paused Stop,
early-cancel and stale-graph races, H2 cleanup paths, strict model-result and
event bounds, SQLite snapshots/correlation limits, generated contracts, served
assets, and ledger invariants.

The final live replay passed with Playwright 1.58.0 and Chromium 145.0.7632.6.
The provider emitted 150 ordered events and the visible UI observed 130 before
terminal reconciliation, proving the former 128-event assumption is gone. A
second slow turn emitted ten events before visible Stop disconnected it and
canonical truth became `cancelled`. The two read-only Work mounts rendered
their bounded live projections. A new server/browser process over the same
state retained the exact capsule session and hydrated the completed and
cancelled request identities without a third provider request. Both distinct
whole-product shutdown receipts were clean, with empty survivor and cgroup
arrays; port 10190 closed and no qualification Python process remained.

The evidence JSON is 11,456 bytes with whole-file SHA-256
`01501b21d8db8a587a7b2d5c1c82eccf7ae09a999f37c594aa2560943816c547`.
The 1440 x 1000 desktop screenshot has SHA-256
`f2b31199b4e5b6efabd93b7e8215e99c9e947678a8630ddcb62bb9b707db094c`;
the 390 x 844 mobile screenshot has SHA-256
`8d611c77aac17979d91c66cafa5466548ca1940d1f64f8ca5a3cb74bedab62de`.
