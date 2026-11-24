# Agent Rocko selected-orchestrator Conversation and Work baseline completion

Date: 2026-08-30

Status: source-complete and real-browser-qualified for Conversation plus the
read-only Work baseline

## Outcome

Agent Rocko now has a real selected-orchestrator Conversation in the unified
shell and two truthful read-only Work views. Master Rocko and every explicitly
authorized sub-orchestrator use their own canonical capsule session and retained
H1 transcript. The same authenticated application services are available to
remote clients through Agent Rocko's one public ingress on port 10190.

This is a bounded baseline, not completion of the entire TQ workspace. The
control-transfer ledger records seven exact, qualified controls against the
74-control primary donor inventory and correctly leaves the full surface
`mount_ready: false`.

## Canonical Conversation boundary

`orchestrators.read action=transcript` reconstructs chronological turns directly
from the selected capsule session's durable hash-linked harness events. The
response includes the exact capsule ID, canonical session ID, stream sequence,
stream-head SHA-256, typed turn status, and bounded older/newer continuation.
It is exposed as:

- `GET /api/v1/orchestrators?action=transcript...` for authenticated remote
  clients;
- the same capability through `/api/ui/v1/orchestrators...` for the first-party
  browser;
- an in-process application-service binding for direct AR callers.

The browser does not request broad `history.read`, search archives, or retain a
second durable transcript. It hydrates the newest page, can load bounded older
pages, and replaces any live draft with canonical truth after a turn.

Conversation handles are keyed by schema version, exact capsule ID, and the
exact session returned by `orchestrators.read?action=capsule`. The ephemeral
`first-party-ui:*` authentication session is never used as orchestration
identity. Limits are explicit:

- 256 lightweight handles and four hot handles;
- 200 retained browser messages, with two slots reserved for a live turn;
- transcript pages of 1 through 100 turns, 50 by default;
- 49,152 UTF-8 bytes for a prompt or canonical assistant message;
- 65,536 SSE events, 8 MiB total stream bytes, and 2 MiB per framed event;
- 65,536 bytes for one complete canonical H1 event payload;
- 256 events for a Chat correlation read, 10,000 transcript scan events, and a
  10,000-event general harness correlation ceiling.

The client validates every transcript, stream event, terminal result, capsule,
session, and request identity. A provider must return a real
`ModelExecutionResult` with the same request ID. Full completion events are
constructed and bounded before append. Crossed, malformed, or oversized output
becomes durable failure. UTF-8 HTTP response encoding now matches the service
layer's byte accounting.

## Security and exact object grants

The first-party browser adds only `orchestrators:read` and
`orchestrators:chat` for this slice; it does not gain `orchestrators:manage` or
broad history authority. Capability scope is followed by an exact live capsule
permission check:

- transcript, pending, and status reads require `read_content`;
- send, approve, and Stop require `publish_content`;
- first-party sessions map to logical `user/user`;
- the master uses its durable bootstrap visibility grant;
- a child requires an explicit capsule-scoped `read_content` plus
  `publish_content` grant for `user/user` before this UI can read and chat;
- `system` and the exact `capsule/<capsule_id>` principal retain their intended
  intrinsic authority;
- a bare principal that happens to equal a capsule ID is denied unless an
  explicit user grant exists.

There is no automatic child inheritance, hidden self-grant, or browser grant
mutation in this baseline.

## Send, reconciliation, and Stop

Send creates one secure browser request identity and requires `stream: true` to
match the streaming transport. The server rejects immediate/streaming transport
mismatches before provider dispatch. Ordered deltas update an app-owned live
draft, then a mandatory transcript read establishes durable result truth. An
uncertain POST is never replayed automatically; unresolved state is shown with
a visible Refresh path.

Stop targets the exact selected capsule and request:

1. post `orchestrators.chat action=cancel`;
2. validate the exact capsule/session/request response;
3. abort the owned browser stream only after the server accepts the command;
4. rehydrate the canonical transcript.

Active cancellation is registered before durable mailbox setup, closing the
early-Stop race before any provider call. Approval-paused and restart-orphaned
turns use the same durable cancellation path. A route unmount only unsubscribes
the visible component, so switching tabs or orchestrators does not invoke Stop
or kill the active handle. Final whole-browser disposal may abort owned
transport as resource cleanup; users are not told that closing a view is the
same as exact durable Stop.

Waiting-approval truth is visible and blocks another send. This UI cut does not
yet expose approval execution controls; Stop is the only effectful action for a
paused turn.

## Backend robustness completed with this cut

- Mailbox enqueue/delivery and terminal transitions use bounded optimistic
  retries and reload current graph/mailbox revisions. Long Chat completion is
  not lost when unrelated graph state changes.
- Active cancellation registration precedes mailbox setup, and cancellation is
  checked before model-provider invocation.
- Mediated H2 admission releases a newly acquired lease if running transition
  or composition fails. Completion, failure, graph-terminalization failure, and
  paused cancellation all attempt fenced lease cleanup.
- If a paused operation cannot be reconstructed or terminalized, cleanup is
  logged and durable H1 cancellation still proceeds. Cleanup errors do not mask
  the primary execution error.
- A resumed multi-turn mediated result is normalized back to the outer H1
  request identity before commit.
- `read_stream_page`, `read_correlation`, and sparse event-type reads hold one
  deferred SQLite snapshot across their related statements. Sparse reads still
  verify selected hash-chain links.
- Correlation and transcript scan limits fail closed, and ordered candidate
  collection avoids quadratic duplicate lookup.
- Stream payload `stream` is a validated boolean and must match the selected
  transport. Unicode JSON is emitted with the same UTF-8 representation used by
  service response bounds.

## Truthful read-only Work baseline

`Work > Active` reads the existing Product State operation source. It displays
only the loaded lexicographic page and labels all counts accordingly: rows on
this page, active/attention states on this page, omissions, continuation,
provider health, freshness, completeness, and safe error state. Every row is
validated against its source authority, revision, generation, event cursor,
watermark, state, phase, job/output counts, and failure code. It intentionally
does not expose mutation, progress percentages, receipts, resource requests, or
job detail yet.

`Work > Orchestrators` uses the targeted `orchestrator-graph` supplemental
Product State provider. It accepts only validated master and sub-orchestrator
capsule summaries, preserves exact parent IDs, and renders a deterministic
loaded hierarchy. The initial page is 25 items; at most three 99-item
continuation pages are followed, and at most 256 capsules are retained. Missing
parents, partial provider truth, and remaining pages are shown rather than
inferred away. This view grants no lifecycle, chat, budget, or mailbox control.

Both Work views consume the shared Product State client and scheduler. They add
no polling loop, frontend store authority, or operation transition owner.

## Donor transfer ledger

TQ's `chat-agent-workspace` entry is now `implemented` with seven exact and
seven qualified mappings:

1. `#chat-messages` to `conversation.transcript`;
2. `#chat-input` to `conversation.prompt`;
3. Enter/send behavior to `conversation.send`;
4. Stop behavior to `conversation.stop`;
5. `#chat-canvas` to `canvas.document`;
6. `#agent-sessions-list` to `work.orchestrators.hierarchy`;
7. `#managed-operation-bar` to `work.active.operation-list`.

The ledger remains honest: the source surface has 74 primary controls, its
fullscreen donor tree is a duplicate rather than another preservation count,
and `mount_ready` remains false. Routes, profiles, attachments, artifacts,
tools, peers, memory, session management, managed-operation writes, approval
execution, and remaining embedded/fullscreen control pairs are still open.

## Verification completed

The final combined Python backend/integration gate passed **180 tests**, with
one skipped symlink-rejection branch because symlink creation is unavailable in
the Windows test environment. It covered:

- harness event-store integrity, concurrent snapshot reads, and correlation
  bounds;
- model runtime replay, strict result identity/type, maximal event payload, and
  durable oversize failure;
- orchestrator permissions, transcript schema, active/paused Stop, early Stop,
  stale graph mutation, mediated tool approval, and every added H2 cleanup path;
- first-party and authenticated HTTP transport, UTF-8 response accounting,
  generated contracts, served UI assets, and control-transfer ledger rules.

The complete UI Node suite passed **67/67**. The directly relevant
Application-client, Conversation, Product State, and Work subset passed
**30/30**, including streams beyond the old 128-event assumption, fragmented
UTF-8 framing, all stream bounds, exact transcript paging, active and paused
Stop, ambiguity without replay, route switching without cancellation, the
200-message bound, invalid Product State rejection, page-only operation truth,
and deterministic capsule hierarchy.

## Real-browser qualification completed

`tests/browser/qualify_conversation_work_slice.py` is the self-contained,
persisted real-browser replay. The final run used fresh isolated state, the real
production `serve` command twice on port 10190, and a deterministic
OpenAI-compatible fixture on a private dynamic loopback port. It proved:

- selected master Conversation hydration through actual UI elements;
- 150 exact provider stream events and 130 visibly processed events before
  terminal reconciliation;
- visible Stop of a second slow turn and canonical cancelled truth;
- both read-only Work mounts;
- clean first shutdown, restart against the same durable state under a new
  distro-instance identity, and completed/cancelled transcript hydration;
- desktop and 390 x 844 mobile screenshots;
- zero unexpected console, page, request, or HTTP errors, while retaining five
  phase-one and three phase-two expected owned finite-stream/stale-read
  `net::ERR_ABORTED` cancellations in evidence;
- a second clean whole-product Stop, empty survivor arrays, and closed port
  10190.

Only two provider requests occurred: one completed stream and one stopped slow
stream. The slow provider emitted ten events before observing disconnect. The
fresh phase-two server/browser process retained the exact `rocko` capsule
session and hydrated the same completed/cancelled request IDs without replaying
the provider. The two distinct receipts are:

- `shutdown-conversation-work-qualification-phase-1`, canonical receipt
  SHA-256
  `660734cc097b9fe81f25ce2cecec47e674d1485bcc9a52bed40560cafe1d7c42`;
- `shutdown-conversation-work-qualification-phase-2`, canonical receipt
  SHA-256
  `cd9777fc71d07b58cf6febaab81a06621bfe7ba199ca77e03a769e824b0e1a16`.

Both receipts report `clean: true`, empty `survivors`, and empty
`cgroup_survivor_pids`. After the run, port 10190 had no listener and no
qualification Python process remained. The development qualifier used the
host's direct Python 3.13.11, Playwright 1.58.0, and headless Chromium
145.0.7632.6; these are test tooling, not shipped product dependencies or a
change to the portable Linux runtime's one direct Python.

Exact persisted evidence is:

- `docs/qualification/2026-08-30-conversation-and-read-only-work-served-ui.json`
  -- 11,456 bytes, SHA-256
  `01501b21d8db8a587a7b2d5c1c82eccf7ae09a999f37c594aa2560943816c547`;
- `docs/qualification/2026-08-30-conversation-and-read-only-work-desktop.png`
  -- 1440 x 1000, SHA-256
  `f2b31199b4e5b6efabd93b7e8215e99c9e947678a8630ddcb62bb9b707db094c`;
- `docs/qualification/2026-08-30-conversation-and-read-only-work-mobile.png`
  -- 390 x 844, SHA-256
  `8d611c77aac17979d91c66cafa5466548ca1940d1f64f8ca5a3cb74bedab62de`.

Four initial live attempts did not produce official pass artifacts. They
exposed deterministic qualifier-only assumptions in order: the first selector
read the user rather than assistant event metadata; the Work script used an
obsolete metadata class name; owned finite-stream/stale-read aborts needed to
be recorded as expected lifecycle evidence, matching the existing browser
gate; and the mobile Stop helper tried to reach the correctly inert closed
navigation drawer. The fifth, final script fixes those explicit assertions,
keeps cancellations visible and bounded, and passed unchanged against the
source hashes recorded in the evidence. No product defect was hidden or
relaxed.

## Dependency and packaging boundary

No local or hosted model was downloaded or invoked for the completed source,
deterministic-test, or browser gates. The browser replay's credential-free
loopback provider emitted deterministic SSE text without weights or inference.
No GPU work, donor engine, ComfyUI worker, TTS worker, or Omni worker was needed.
This slice added no Python interpreter, venv, npm runtime dependency, daemon,
public port, or donor service. It continues to use the product's one direct
Python and existing shared listener on port 10190.

The portable Linux image was not rebuilt in this operation. The pending browser
script uses installed Playwright only as development qualification tooling; it
does not add Playwright or its private fixture to the shipped product.

## Remaining boundary and next slice

Known deliberate limits are:

- no reattachment to an in-flight SSE connection after a full browser/server
  process restart; canonical terminal or unresolved truth hydrates instead;
- a rare concurrent transcript `has_newer` result requires visible Refresh;
- no browser approval execution, route/profile editing, attachments, tools,
  peers, memory, artifact management, session management, or operation writes;
- Work shows summaries and ownership only, not detailed process controls;
- the complete donor surface is not mount-ready;
- browser approval execution and the broader long-session/multi-window donor
  qualification remain later gates; this exact Conversation/Work replay is
  complete.

The next UI implementation slice is **Operations core**. Models and optional
engine installation remain after that slice; no Models work is implied by this
completion report.
