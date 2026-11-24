# Agent Rocko four-distro UI integration blueprint

Date: 2026-08-29

Status: authoritative UI integration direction; shell and Welcome foundation
implemented in source, specialist donor mounts pending

## Purpose and authority

This document is the navigable synthesis for bringing the useful interface
behavior of TQ Server, Omni Studio, TTS Server, and the authoritative Linux
Video Maker Editor into one Agent Rocko interface.

It consolidates:

- `CURRENT-USER-DIRECTIVES.md`;
- `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` section 33;
- ADR 0049;
- the four 2026-08-29 donor UI audits under `docs/migrations`;
- `config/migration/ui-control-transfer-ledger.json`.

The latest user directive remains the highest authority. This blueprint does
not make a reserved shell route, declared capability, donor route, or polished
prototype into a live feature. It distinguishes what exists now from what must
still be implemented and qualified.

## Settled outcome

Agent Rocko presents one task-oriented product, not four applications inside a
launcher. Users navigate by intent: talk with an orchestrator, manage work,
create media, find artifacts, edit projects, manage models, observe operations,
use the API, or change settings.

Flattening has two equally important obligations:

1. Remove donor seams: duplicate settings, model managers, logs, public ports,
   shutdown buttons, state stores, pollers, and competing chat/orchestration
   authorities.
2. Preserve specialist depth: exact parameters, defaults, scopes, conditional
   requirements, progress, cancellation, recovery, artifacts, provenance, and
   advanced editor behavior.

A calm initial view is progressive disclosure, not a reduced product. Basic
controls appear first; Advanced and Expert depth remains reachable and covered
by exact contract tests.

## Product boundaries that do not change

- The supported VME donor is `E:\video-maker-editor\web`.
- `E:\video-maker-editor-windows` is excluded. It must not be inspected,
  transferred, packaged, or treated as a fallback donor without a new explicit
  user instruction.
- The distro retains one direct Agent Rocko-owned CPython 3.14.7 installation.
- A venv is not the default architecture. Any compatibility environment still
  requires a reproduced irreconcilable conflict and explicit review.
- The product retains one public Agent Rocko ingress on port 10190. Private,
  AR-managed IPC or loopback listeners may exist only where an upstream engine
  genuinely requires process isolation; they are not user-facing ports.
- Donor APIs remain available to authorized independent clients through the
  unified ingress. AR's own UI and harness use the same typed application
  services without unnecessary public-HTTP loopback.
- No model was loaded and no GPU-backed inference was run for these UI audits
  or this blueprint. GPU/model qualification remains deliberately deferred.
- No browser visual-QA claim is made. Source contracts are audited, but the
  host browser-attachment path did not reach page interaction; desktop,
  responsive, keyboard, and visual behavior still require deliberate browser
  qualification.

## Stable information architecture

Primary navigation is grouped into Start, Create, and System. Canvas is
contextual to an orchestrator and is not a global singleton.

| Group | Workspace | Product responsibility | Current UI status |
| --- | --- | --- | --- |
| Start | Welcome | Conditional first-use guidance and readiness | Foundation renderer implemented |
| Start | Home | Quiet current-state and attention summary | Foundation renderer implemented |
| Start | Chat | Selected master/sub-orchestrator workspace | Route and contextual tabs reserved; specialist mount pending |
| Start | Work | Cross-orchestrator portfolio, Inbox, schedules, history, and control | Reserved |
| Create | Create | Outcome-oriented Speech, Image & Video, Music & Audio, editing, and workflows | Reserved |
| Create | Media | One artifact library, viewer/player, metadata, and lineage | Reserved |
| Create | Projects | Durable projects, Linux VME, and deliverables | Reserved |
| System | Models | Library, install, load/place, loaded instances, routes, capacity, engines, Playground | Reserved |
| System | Operations | Observe, evaluate, train, respond, govern, investigate | Overview foundation mounted; specialist views reserved |
| System | API | Unified server state, contracts, reference clients, and independent-use documentation | Reserved |
| System | Settings | One searchable scoped configuration authority | General and Appearance foundation mounted; durable service pending |

This map supersedes the earlier global primary Canvas entry. It also avoids one
global tab per model, engine, loaded instance, donor, or orchestrator.

## Welcome and first successful use

Welcome is the default route when its preference is absent. It can hide its own
tab, and `Settings > General` can show and reopen it. Hiding Welcome removes no
documentation or capability.

The early source implementation stores only this visibility preference on the
device. It must remain labeled local until the durable Settings authority is
bound.

The mature Welcome journey should be driven by live authoritative state:

1. Show exact build, product health, disk, and resource readiness.
2. Explain the lean base and offer optional engines, models, CLIs, and creator
   packs only after exact size, license, dependency, disk, build, and estimated
   time/cost previews.
3. Configure a hosted/native provider or install a local route.
4. Confirm routing and readiness without implicitly loading a model.
5. Introduce Master Rocko and complete one bounded chat.
6. Optionally create a sub-orchestrator or a creator artifact.
7. Point to whole-product Stop, recovery, logs, API documentation, and
   Settings.

Unknown or unavailable readiness is displayed as unknown or unavailable. It is
never converted to a healthy zero or completed checklist item.

## Master and sub-orchestrator workspace

TQ's UI has one global Chat object, active session/profile/operation, message
array, and Canvas boundary. Changing profile clears visible state. That
singleton frontend architecture must not transfer.

AR uses an `OrchestratorWorkspaceRegistry` concept keyed by:

```text
capsule_id
session_id
optional operation_id
```

Each durable master or sub-orchestrator receives independently switchable
views:

| View | Ownership and content |
| --- | --- |
| Chat | Retained conversation, streaming, attachments, typed results, approvals, and route controls |
| Canvas | Capsule-owned references, previews, revisions, source, details, and bounded presentation state |
| Process | Steps, route/reasoning allocation, time, budgets, blockers, progress, pause/resume/steer/cancel, and next action |
| Team | Sub-orchestrators, workers, reviewers, verifiers, assignments, mailboxes, and ownership |
| Context | Active context, history, recall, memory provenance, checkpoints, fork/resume, and workspace/branch identity |
| Artifacts | Exact inputs/outputs, revisions, lineage, project/media links, and open-in-workspace actions |
| Evidence | Receipts, claims, verification, independent review, failures, trace, and correlated logs |
| Manage | Resources, tools, methods, sharing, permissions, lifecycle, recovery, archive, clone, and export |

Master Rocko owns a normal capsule workspace and an authorized CEO portfolio
in Work. A sub-orchestrator has the same shape within its granted visibility
and authority. Workers, reviewers, and verifiers remain beneath their owning
orchestrator unless deliberately promoted to durable user-facing capsules.

A profile is reusable configuration. It is not an orchestrator, conversation,
Canvas, or workspace identity, and profile changes must never destroy another
capsule's state.

### Durable Canvas boundary

The Chat route and Canvas tab are only presentation. Before Canvas can be live,
AR needs a named durable per-capsule Canvas authority containing bounded
presentation and reference data:

- Canvas ID, capsule owner, and optional session/operation/project scope;
- schema version, revision, change token, timestamps, and lifecycle;
- nodes holding stable artifact/document/URL references and bounded notes;
- edges, groups, layout, viewport, and selected revision references;
- provenance and permission labels.

Canvas does not duplicate artifact bytes, project documents, conversations,
logs, media, or model state. Commands use optimistic revision checks, and views
recover from bounded snapshots plus ordered event catch-up.

## Global Work

Work projects cross-capsule state without merging or re-owning it:

- active, waiting, blocked, paused, completed, and failed operations;
- orchestrator ownership tree and authorized direct entry;
- workers, verification, review, evidence, retry, and cleanup;
- schedules, next dispatch, history, recovery, and resume/fork;
- Inbox for approvals, policy gates, conflicts, incidents, and blocked user
  decisions.

Every item links to its exact capsule and operation. Work consumes the existing
orchestrator, operation, scheduler, resource, and approval authorities; it is
not another scheduler or persistence layer.

## Workspace ownership map

### Models

Models owns all model-facing administration:

- **Library:** definitions, revisions, formats, capabilities, license/privacy,
  size, installed state, and Hub discovery.
- **Install:** optional engines/models/components, shared dependency and blob
  impact, download/build/update/repair/remove, cancellation, and rollback.
- **Load & Place:** device, free memory, reserve, precision, context,
  replicas/sharding, CPU spill, and exact preflight.
- **Loaded:** live instances, warm state, resource owner, endpoints,
  load/unload/reload, and cleanup.
- **Routes:** aliases, eligible endpoints, limits, fallback, cost, policy, and
  routing explanation.
- **Capacity:** GPU/RAM/context/queue/provider quota and what-if plans.
- **Engines:** llama.cpp variants, vLLM, hosted providers, native CLIs, TTS,
  Omni, ComfyUI, and future optional runtime readiness/version/evidence.
- **Playground:** explicitly direct model inference with no implicit agent,
  durable memory, tools, or hidden orchestration.

Credentials and provider sessions belong in Settings. Actual install, load,
placement, unload, update, repair, and removal actions stay in Models and its
shared job plane.

### Create

Create starts from the desired outcome:

- Studio/task launcher;
- Speech;
- Image & Video;
- Music & Audio;
- Audio Edit & Finish;
- advanced Comfy Workflows.

Every creator surface follows one disclosure ladder:

1. essential input, output, and quality/speed intent;
2. recent or recommended engine/model/voice/workflow;
3. references, style, timing, destination, and output options;
4. exact selected-engine parameters and dry-run/preflight;
5. placement, dependencies, manifests, logs, diagnostics, and raw request.

Engine-specific dialects and required fields remain exact. A generic form may
not erase TTS style syntax, reference rules, ACE solver controls, Comfy
placement, or other specialist behavior.

Omni direct chat becomes Models Playground. Agentic creator assistance becomes
an explicit creator capsule. An `Ask Rocko` action passes a bounded contextual
packet; it does not copy the entire project or create another chat authority.

### Media

Media is the one artifact-facing authority for generated, imported,
transformed, edited, rendered, and delivered content. It owns virtualized
grid/list browsing, search/filter/collections, playback, waveforms/captions,
technical and generation metadata, provenance, and lineage.

TTS references/chunks/finals/edits/captions, Omni and Comfy outputs, VME media
bin entries, orchestrator outputs, and final renders retain their specialist
metadata but resolve through stable AR artifact identities. Donor response
histories and editor-local media databases do not remain competing stores.

### Projects

Projects owns discovery, revisions, deliverables, and specialist editor entry.
The Linux VME owns video timeline/project semantics while consuming AR project,
artifact, operation/job, resource, creator, and shutdown authorities.

### Operations

Operations provides one center:

- **Overview / Inbox:** health, attention, active work, approvals;
- **Observe:** Model Meter, routing/capacity, Context & Memory, collectors;
- **Evaluate:** fixed suites, comparisons, regressions, readiness;
- **Training:** optional datasets, recipes, runs, checkpoints, evaluation,
  export, and lineage;
- **Respond:** incidents, alerts, systems/providers, timelines, and authorized
  recovery rehearsals;
- **Govern:** tools, approvals, changes, drift, data, retention, and audit;
- **Investigate:** trace search, logs, replay, evidence, source/adapter health,
  diagnostics, and maintenance.

The six TQ shadow projects are UX/data donors, not live dashboards. Their data
must remain labeled simulated, fixture, stale, partial, unavailable, estimated,
or observed as applicable. Read-only observation precedes mutation. Controls
need exact targets, impact preview, authority, confirmation where appropriate,
receipt, and rollback/recovery.

### API

API explains and operates the one AR server contract: discovery, current
availability, authentication, OpenAPI/schema, examples, reference client,
events, artifacts, compatibility adapters, and independent use. It never
reveals donor-private ports or creates a second route authority.

## Unified Settings taxonomy

Settings is one searchable configuration home with six stable areas:

| Area | Durable settings and policy |
| --- | --- |
| General | Welcome/startup, navigation, language, notifications, ordinary defaults |
| Appearance | Theme, density, motion, accessibility, visualization palette, saved layout preferences |
| Intelligence | Agent/orchestration profiles and defaults; model/compute defaults; providers/accounts/native CLI sessions; memory/context; permissions, quality, safety, kill switches, approvals |
| Creation | Durable Speech, transcription, image, video, music, audio, media, and Video Editor defaults |
| System | Components/updates, storage/retention, API/remote access, diagnostics, recovery, backup, guardian, and shutdown policy |
| Advanced | Compatibility, runtime limits, developer terminal, contracts, raw diagnostics, and export |

Every value displays scope and provenance:

```text
app
user
project
orchestrator capsule
engine/profile
session
```

Values with different scopes are not silently flattened into one global value.
Per-generation and per-operation parameters stay in the relevant workspace.
Install/load/remove, cleanup, and current job actions remain in Models,
Operations, Create, Media, or Projects. Settings stores reusable policy and
defaults and links to those actions.

Current AR declares `settings.read` and `settings.manage`, but they are not
production-bound. General and Appearance foundation controls do not yet prove
durable Settings migration.

## Donor-to-AR transfer map

### TQ Server

TQ contributes the mature harness interaction and model administration depth,
but its monolithic DOM, mixed navigation, runtime DOM repair, duplicate Chat
trees, and singleton state do not transfer.

| TQ surface | AR destination | Required treatment |
| --- | --- | --- |
| Model Hub | Models > Library / Install | Preserve search, metadata, downloads, cancellation; use shared jobs |
| llama.cpp loader | Models > Load & Place / Engines | Preserve all 37 audited controls and exact compatibility keys; optional engines |
| vLLM loader | Models > Load & Place / Engines | Preserve all 27 audited controls; optional pack, not base bloat |
| Remote providers, Codex/Grok CLI, LM Studio | Models > Routes/Engines plus Settings > Intelligence | Separate secrets/accounts from route and load state |
| Chat and Canvas | Selected orchestrator Chat workspace | Replace singleton and duplicate DOM with one keyed component and durable Canvas |
| Managed operations | Work and contextual Process | Preserve plan/start/review/steer/limits/routes/budget/retry/pause/resume/stop/detach |
| Fleet | Models Loaded/Routes/Capacity plus Operations Observe | Split lifecycle, routes, admission, health, and utilization by owner |
| Patterns/methods/skills | Contextual orchestration, Evaluate, Training, Advanced | Preserve useful methods without one crowded global tab |
| Gates | Work/Operations Inbox | Exact approval target and owning operation link |
| Tools/Memory | Selected workspace plus Operations | Preserve scope, provenance, trust, expiry, performance, and history |
| Terminal/Debug | Operations > Investigate / Advanced | Optional and permission-gated |
| TQ Settings | Unified Settings and owning workspaces | Keep defaults/policy; move jobs, maintenance, and load actions out |
| Six shadow dashboards | Operations | Recompose; remain unmounted/simulated until real adapters exist |

TQ's broken generic `pages/dashboard.html` and `pages/settings.html` are retired
placeholders. The six shadow applications do not bring six framework trees or
servers into AR.

### Omni Studio and ComfyUI

Omni contributes a broad creator, workflow, engine, Media, and remote-API
surface. Its fourteen-page navigation and independent install/runtime/job/log
authorities do not transfer.

| Omni surface | AR destination | Required treatment |
| --- | --- | --- |
| Task-first Home | Welcome plus contextual Models/Settings links | Preserve guidance; retire `_renderLegacy` |
| Direct Chat | Models > Playground | Keep direct-inference semantics; reuse good streaming/attachment interaction ideas in AR Chat |
| Media Library | Media | Add cursoring, virtualization, true bounded batches, note editing, composition, prune, and explicit media cleanup |
| Workflows | Create > Image & Video > Workflows | Preserve analyze-before-run and placement; generate typed parameter forms and link durable progress/artifacts |
| Comfy engine/queue | Operations > Engines/Jobs | Keep instances private, exact cancel/clear/unload/free-memory scopes, one ingress |
| Comfy models/custom nodes/assets | Models | Unified install/update/upload/removal and shared storage impact |
| Native Comfy canvas | Advanced Create workspace, detachable only behind a safe same-origin/local contract | Do not publish raw internal URLs |
| Audio Lab | Create > Music & Audio | Preserve Generate/A2A/Inpaint/Unconditional/VAE/Score; CLAP only when ranking/scoring is selected |
| ACE-Step | Create > Music & Audio | Group tasks progressively; preserve all solver, planner, reference, transform, and LoRA fields |
| MiniMax Music 3 | Create > Music & Audio | Optional; separate job cancel from engine unload |
| MOSS TTS/SFX | Create > Speech and Music & Audio | Optional compatibility pack; preserve expert fields and add honest job/cancel behavior |
| Models/Runtime | Models plus Operations | Always show no-weight analysis before heavy load; split configuration from runtime state |
| API access | API and Settings > System | Preserve `/api` and compatible `/v1` behavior through unified ingress |
| Testing | Models > Playground / Advanced diagnostics | Retire as a top-level page; capability-gate modalities |
| Logs | Operations > Investigate | Use structured, correlated, durable logs |
| Voice/TTS roadmap page | Retire | Replace with the real TTS Server transfer and qualified Omni speech engines |

Specific defects must be repaired rather than copied: stale capability tables,
first-activation session loading, raw Comfy ports, missing visible load analysis,
ACE's unusable output-name select and ignored timeout argument, Audio Lab's
unnecessary CLAP requirement, workflow runs that drop parameter overrides, and
creator paths that retain internal media as base64.

### TTS Server

The Linux TTS UI donor is `E:\tts_server\server\static`; the older
`E:\tts_module` is excluded. The donor has no Settings tab. Its six pages are
redistributed by ownership.

| TTS surface | AR destination | Required treatment |
| --- | --- | --- |
| Setup/model cards | Models > Install / Speech Engines | Preserve 19 speech engines plus Whisper discovery, rich install state, cancel, repair, remove, and shared dependencies |
| Server/workers | Models > Load & Place and Operations > Engines | Preserve device/precision/VRAM and add existing load/unload/restart/log/scale operations |
| Voices | Media plus Create > Speech picker | Stable audio artifacts, metadata, rename, search, transcription options, safe deletion impact |
| Testing page | Create > Speech | Rename as the real composer; preserve full engine-specific schema and progressive disclosure |
| Jobs/editor | Media and Create > Audio Edit & Finish | Preserve non-destructive waveform/range/effect workflow under one artifact/job authority |
| Logs | Operations > Investigate | Replace query-token stream and local log authority |
| TTS shutdown | Global AR Stop | Retire donor lifecycle control |

The complete 47-field speech request must be classified. Important current UI
omissions include ordered `reference_audios`, `reference_audio_name`,
`save_path`, delivery/SRT controls, `speaker_idx`, explicit `mode`, and M4A.
Required references must come from schema authority, including F5 and
VibeVoice, not a new hard-coded frontend table. Bark, Dia, Fish, VoxCPM2, and
Orpheus style dialects remain engine-specific.

The audio editor keeps its non-destructive behavior. Its missing backend `pad`
effect and drifted 15-effect frontend manifest require one enriched typed
effect schema before transfer. The Voice playback object-URL leak must not be
carried forward. Long speech uses durable jobs and artifacts rather than a
100-entry browser history of inline base64 blobs.

### Linux Video Maker Editor

VME remains a coherent specialist editor inside AR, not a separate application
or settings authority.

| Linux VME surface | AR destination | Required treatment |
| --- | --- | --- |
| Editor core, preview, timeline, properties, transitions | Projects > Video Editor | Preserve full editing semantics and bind revision-checked project commands |
| Render/output | Editor Render/Deliver plus Operations | Preserve complete configuration and durable render/cancel/retry state |
| Project/JSON Studio | Projects > Advanced inspector | Preserve validation, diff, patch preview, recovery, and stale-revision rejection |
| Production Tracks | Contextual track helper | Repair missing trigger/init; do not delete useful unfinished behavior |
| Music/Audiogen | Create > Music & Audio plus contextual insert | Shared artifacts and explicit project revision command |
| TTS | Create > Speech plus contextual text/timeline action | Keep project/global scope distinct and correlate speech/captions/insertion |
| AI Images/Video and Full Video | Create plus explicit creator capsule | Preserve parameters without a hidden second orchestrator |
| Old VME orchestrator UI | Retire as an authority | Transfer useful planning through a normal AR creator capsule |
| Provider/model/CLI configuration | Settings > Intelligence and Models | Keep per-project overrides in project inspector |
| GPU/model state | Models and Operations | Read shared resource authority; no editor poller |
| Optional assets | Models > Install | Transactional, opt-in, deduplicated component workflow |
| Storage | Settings > System plus Operations cleanup | Exact scope/bytes/references/impact/receipt |
| About | Welcome/Help | No duplicate application identity |
| Shutdown | Global AR Stop | Retire donor shutdown |

The donor core has 357 statically counted controls, the project/JSON area 75,
Production Tracks 4, music/audio 20, TTS 42, AI tools 156, About/GPU 12,
optional assets 5, and storage 7. None may be called transferred from aggregate
counts alone; each needs an exact ledger record.

## Detachable VME contract

Embedded and detached editors are two views of one canonical versioned project
and job document:

1. Both open the same `project_id` and revision stream.
2. Mutating commands carry the expected revision/change token and are accepted
   or rejected by the server's one project authority.
3. Each view receives a bounded snapshot and ordered revision/event catch-up.
   Browser-to-browser messages may accelerate hints but are never authoritative.
4. Each window owns only small disposable presentation state. It does not copy
   the timeline document, media bytes, render queue, or operation.
5. Opening another view never starts another job.
6. Closing a view unsubscribes and releases that view's media/listener/timer/
   stream/object-URL resources. It never cancels a render or generation.
7. Cancel remains a separate exact job command.
8. Multi-monitor layout restoration is optional, bounded, versioned, and
   independent from project data.

This pattern may later support detached logs, training monitors, media
previews, comparisons, and selected-orchestrator Chat.

## Exact control-transfer method

The migration ledger currently records donor surfaces and dispositions. It is
not yet a control-parity ledger: all listed surfaces are `mount_ready: false`,
all control arrays are empty, and all exact/qualified mapping counts are zero.
The Omni TTS roadmap placeholder is deliberately retired, not mounted.

Before any donor area mounts:

1. Assign the surface one disposition: Preserve, Improve, Unify, Optional pack,
   Compatibility, or Retire.
2. Inventory every static and generated control, selector family, action, and
   response projection.
3. Create one record per actual control containing:

   ```text
   donor and source path
   source selector/control identity, label, and type
   workflow and scope
   exact wire field name and type
   default authority
   units, bounds, and options
   visible-when and required-when rules
   source endpoint/request/response fields
   AR capability and destination view
   artifact input/output role
   progress, error, cancel, retry, and recovery contract
   disposition and transfer state
   round-trip, lifecycle, accessibility, and qualification evidence
   ```

4. Bind the control to an authoritative typed schema or an explicit adapter for
   complex workflows. DOM IDs are never treated as wire contracts.
5. Build a typed view model, validate the outgoing request against the exact
   capability schema, invoke the one application-service client, validate the
   response, and prove request-to-form round-trip.
6. Prove defaults, scope, visibility, conditional requirements, enum values,
   numeric ranges, units, errors, progress, cancel, retry/recovery, artifacts,
   and cleanup.
7. Prove that renamed, omitted, stale, unsupported, or silently dropped fields
   fail qualification.
8. Mark the surface qualified and `mount_ready` only when ledger coverage and
   evidence are complete.

Schema-generated controls are appropriate only when the schema also provides
labels, units, ordering, help, conditional requirements, and safe recommended
ranges. A raw JSON escape hatch is not a replacement for an expert UI.

## Shared job, progress, spinner, and cancellation contract

Downloads, installs, updates, model loads, creative generation, Comfy queues,
speech, transcription, editing, rendering, evaluation, training, exports,
cleanup, and recovery consume one durable operation/job projection.

The common vocabulary is finite and capability-specific, for example:

```text
planning -> awaiting_confirmation -> queued -> starting -> running
         -> cancel_requested -> cancelled
         -> completed
         -> failed / timed_out / indeterminate / stale
```

Each visible job carries:

- stable job, operation, trace, and correlation IDs;
- exact owner and target: capsule, project, workflow, engine, worker, instance,
  model, artifact, and source identifier as applicable;
- durable phase, message, freshness, and timestamps;
- determinate numerator/denominator/rate/ETA only when authoritative;
- bounded structured log tail plus durable log link;
- cancellable/retryable/recoverable flags and exact scope;
- structured failure and next recovery action;
- output artifact link and cleanup/resource-release receipt.

A spinner without job identity, current phase/activity, freshness or timeout,
cancel semantics, and a terminal failure path is forbidden. Unknown progress is
shown as indeterminate with current activity and elapsed time; the UI never
invents a percentage. Queue acceptance is not completion, a Cancel request is
not a terminal cancelled receipt, and a creator Cancel is not an engine unload
unless the exact contract requires it.

## Browser state, performance, and resource architecture

The four donor controllers must not run side by side. Each browser window uses:

- one canonical generation-aware product snapshot;
- one detailed product event stream;
- at most one bounded fallback poll scheduler when streaming is unavailable;
- one in-flight read per backend resource, fanned out to consumers;
- selector-based subscriptions so unrelated views do not rerender;
- ordered cursor catch-up, stale-state removal, and deterministic resync;
- bounded exponential reconnect backoff with jitter;
- coalesced high-rate telemetry and animation-frame-bound visual updates;
- route/view lifetimes that explicitly own and dispose resources.

### Bottleneck gates

- No polling loop is copied into a mounted page, workspace, dashboard, or
  detached window.
- Hidden views stop detailed subscriptions, expensive painting, playback frame
  loops, and periodic DOM rebuilds.
- Large model, media, voice, project, job, history, log, trace, and artifact
  collections are cursor-paginated and virtualized.
- Canvas and VME render only visible nodes/tracks/clips plus bounded overscan.
- Waveforms and thumbnails are bounded derivatives, not full media retained in
  browser memory.
- Bulk mutations use bounded batch operations rather than long sequential
  per-item request loops.
- Pointer, wheel, resize, slider, telemetry, and timeline events are coalesced;
  they do not trigger full-document serialization or workspace rebuilds.
- Model discovery, status, form rendering, and preflight do not autospawn or
  load weights.
- Installed, process-running, weights-loaded, job-accepted, output-produced,
  and output-verified states remain distinct.
- New concurrency is introduced only after measurement shows an independent,
  resource-safe bottleneck. Clever speculative prefetch or background work is
  not assumed to be faster.

### Memory and cleanup gates

- The orchestrator registry keeps lightweight handles for many capsules and
  only a small bounded LRU of hot rendered workspaces.
- Full transcripts, media, artifacts, logs, and histories remain server-owned
  and load in bounded windows.
- Cache keys include stable identity and revision. Eviction releases browser
  resources but never deletes durable work.
- Every view owns and disposes its event listeners, timers, fetch abort
  controllers, streams, observers, media elements, decoders, waveform buffers,
  animation frames, and object URLs.
- Every object URL has one explicit owner or reference count and is revoked on
  replacement, failed load, cancellation, completion, unmount, Stop, and window
  close as applicable.
- Inline base64 media histories are compatibility-only for bounded small
  previews. Normal internal work passes stable artifact references or bounded
  streams.
- No arrays, logs, event queues, retry loops, undo/redo stacks, thumbnail
  caches, workspace caches, or response histories grow without explicit bounds
  and eviction.
- Stale asynchronous results carry generation/ownership tokens and cannot
  overwrite a newly selected artifact or workspace.
- Opening multiple views never duplicates a backend job, model load, decoded
  media authority, or mutable document.
- Whole-product Stop aborts UI requests/streams, disposes client resources, and
  invokes the existing bounded zero-survivor AR shutdown authority.

These are acceptance requirements under **Speed is King; Quality is God**.
Speed means lower time to a correct accepted result without sacrificing exact
scope, revision, authorization, cancellation, evidence, recovery, or cleanup.

## Known prerequisites and honest gaps

The following must close before specialist donor UI can be called live:

1. **Browser-safe first-party application-service session -- completed in ADR
   0050.** The same-origin, short-lived, scoped session now enforces
   loopback/Host/Origin/Fetch Metadata, CSRF, bounded request IDs/deadlines/
   rate/body bytes/concurrency/replay, and shutdown revocation/cancellation.
   No reusable credential is present in source, DOM, storage, logs, or query
   strings. It invokes the same registry as direct and remote callers rather
   than creating a second business API.
2. **Product-state/job projection-source inventory.** Enumerate the existing
   health, component, resource, operation, artifact, creator, model, harness,
   and lifecycle projections and their revision/cursor/ownership limits. This
   is not an inventory of LLM providers.
3. **Backend aggregate projection and cursor authority.** Compose a read-only
   `ProductStateProjectionAuthority` over those owners, connect all job types
   to the common finite states, and provide a generation-aware bounded cursor/
   event plane with deterministic resync. SSE is delivery; the cursor is
   reconnect authority. Add one explicit least-privilege aggregate-read
   capability rather than dynamically granting every source scope.
4. **Generation-aware browser product state.** Layer one `ProductStateClient`
   on `FirstPartyApplicationClient` for selector subscriptions, ordered
   catch-up/resync, bounded caches, one fallback poller, hidden-view suspension,
   and deterministic disposal before donor controllers are mounted.
5. **Durable Settings authority.** Production-bind `settings.read` and
   `settings.manage` with revisions, scope/provenance, conflict handling, and
   migration from explicitly local device preferences.
6. **Durable Canvas authority.** Add revisioned, per-capsule Canvas documents,
   bounded snapshots/events, permissions, and reference-only content.
7. **Keyed orchestrator workspace client.** Replace TQ's singleton behavior with
   capsule/session/operation keyed state, hot-workspace bounds, restoration,
   and deterministic teardown.
8. **Exact control records.** Populate and qualify the migration ledger one
   vertical slice at a time. Surface-level inventories are not enough.
9. **Schema gaps.** Enrich TTS effect schemas, consume authoritative TTS
   required fields/capabilities, build workflow parameter schemas, and replace
   stale frontend modality/engine tables.
10. **VME detached transport and view lifecycle.** Implement one project
   authority, revision stream, conflict resync, bounded view state, and full
   disposal behavior.
11. **Operations live adapters.** Connect the shadow concepts to real
    observability, context, evaluation, training, incident, and governance
    authorities. Until then they remain visibly unavailable or simulated.
12. **Browser qualification.** Complete desktop/mobile visual review, keyboard
    and assistive semantics, reduced motion/high contrast, focus recovery,
    repeated switching, long-session, large-library, and multi-window resource
    tests.

Donor-specific defects remain transfer work, not reasons to delete useful
features: VME Production Tracks is unreachable but valuable; TTS has an
unfinished stream-ticket design and schema/UI drift; Omni has capability,
timeout, load-preview, raw-port, and polling gaps; TQ has duplicate Chat DOM,
singleton state, fragile DOM reparenting, and fixture-only shadow dashboards.

## What is implemented now

Current source implements the AR-owned shell foundation:

- Start/Create/System grouped primary navigation;
- conditional Welcome as the initial route when not dismissed;
- Welcome hide and `Settings > General` restore/reopen behavior;
- Home foundation;
- Chat's declared selected-orchestrator tabs: Chat, Canvas, Process, Team,
  Context, Artifacts, Evidence, and Manage;
- Work destinations including Inbox and History;
- Models destinations including Loaded, Capacity, Engines, and Playground;
- the six Settings secondary areas;
- Operations Overview;
- Settings General and Appearance foundation surfaces;
- coalesced product-state reads with bounded timeouts, one owned polling timer,
  hidden-view pause/abort, and BFCache-safe resume;
- a three-item cap for transient toast nodes and their timers;
- a first-party `HttpOnly` session plus module-memory CSRF boundary over the
  canonical application-service registry;
- one bounded browser application client for health and Stop, with exact JSON
  limits, deadlines, cancellation, and GET-only reauthentication;
- legacy AR page-token shutdown removal, comprehensive payload-free UI-session
  audit events, shutdown revocation, and active request/stream cancellation;
- transitional legacy loopback mutation guards with exact peer/Host/Fetch
  posture, a nonsecret explicit compatibility marker, JSON enforcement where
  required, and segment-bounded TTS proxy matching; these routes remain queued
  for typed v1 migration and retirement;
- exact first-party/remote native artifact response accounting, a bounded
  markerless-media deadline, cooperatively cancellable verify/range I/O, and
  transaction-safe artifact import/deletion recovery;
- honest unmounted states for specialist destinations;
- static assets on the existing AR ingress with no new frontend framework,
  package manager, daemon, Python, venv, or public port.

Welcome, Home, Operations Overview, Settings General, and Settings Appearance
are the only mounted foundation renderers named by ADR 0049. The Welcome
preference is local-only until Settings is production-bound.

Native Media remains deliberately dormant: the initial browser scope excludes
`artifacts:read`, and every current delivery/Range request still performs a
full-file SHA-256 verification. A safe bounded integrity-reuse design or an
equally explicit alternative is a Media activation/performance prerequisite.

## What is reserved, not implemented

The following are information architecture and mount identities, not live donor
parity:

- durable master/sub-orchestrator Chat and Canvas workspaces;
- global Work portfolio and Inbox behavior;
- Models Hub/install/load/loaded/routes/capacity/engines/Playground controls;
- Create Speech, Image & Video, Music & Audio, Audio Edit & Finish, and Comfy
  workflows;
- unified Media and Projects interfaces;
- embedded or detached VME editor;
- live API workspace;
- durable Settings service and migrated donor settings;
- specialist Operations dashboards and control actions;
- any donor control listed in the migration ledger.

No donor UI slice is currently `mount_ready`. The audits establish coverage and
direction; they do not prove browser behavior or runtime parity.

## Ordered implementation slices

The next work should stay bounded and dependency-ready. A later slice may not
claim the prerequisite supplied by an earlier slice until its tests pass.

### Foundation prerequisites

1. **First-party UI session and typed client -- complete.** ADR 0050 supplies
   the secure same-origin session, CSRF/origin controls, deadlines, request
   identity, typed results/errors, event authentication, native media admission
   boundary, shutdown revocation, and deterministic client disposal.
2. **Product-state/job source inventory -- next.** Record each current source,
   authority, identity, schema, freshness, revision/cursor, lifecycle, bounds,
   and required read scope. This is projection-source work, not model-provider
   discovery.
3. **Backend product-state/job authority.** Compose the read-only
   `ProductStateProjectionAuthority`, common durable job projection, and one
   bounded generation/cursor event plane. Give it an explicit least-privilege
   aggregate-read capability; do not turn it into a scheduler or mutation
   owner.
4. **Browser ProductStateClient.** Layer selector/cache/stream lifecycle on the
   existing `FirstPartyApplicationClient`, with ordered resync, bounded stores,
   one fallback poller, hidden-view suspension, and disposal/leak tests.
5. **Durable Settings.** Revisioned scoped settings, search tree, provenance,
   conflict behavior, device-preference migration, and General/Appearance
   cutover.
6. **Durable Canvas.** Per-capsule reference/presentation documents, optimistic
   commands, bounded event catch-up, coalesced interaction writes, and restart/
   conflict tests.
7. **Keyed workspace registry.** Add the bounded hot-workspace LRU, independent
   capsule/session/operation restoration, deterministic teardown, and one
   responsive component rather than duplicate docked/fullscreen trees.

### First live product surfaces

8. **Selected-orchestrator Chat plus Work baseline.** Mount one master and one
   sub-orchestrator through existing capsule/application-service authorities;
   prove independent Chat/Process/Team/Context/Artifacts/Evidence state,
   approvals, switching, restart, cancellation, and cleanup.
9. **Operations core.** Mount the shared Job Center, structured Logs,
   worker/engine state, resources, and Inbox first. These become the support
   plane for every later specialist slice.
10. **Models first vertical slice.** Start with Library/Hub and one optional
   install/load route. Populate every exact control record, show no-weight
   preflight, and prove job, cancellation, update, removal-impact, route,
   lifecycle, and cleanup behavior before broad engine expansion.

### Creator and artifact convergence

11. **Speech plus voice artifacts.** Transfer the TTS composer, voice library,
   full 47-field classification, schema-required behavior, durable jobs,
   captions, verification, artifacts, and bounded playback. Add engines one
   qualified schema adapter at a time.
12. **Media plus Audio Edit & Finish.** Build the one cursor-paged artifact
   library and player, then transfer the non-destructive audio editor against
   one enriched effect schema and deterministic media cleanup.
13. **Omni task slices.** Transfer Comfy workflow analysis/execution first,
    followed by Audio Lab, ACE-Step, MiniMax, MOSS, and other creator families
    one at a time. Use shared Models, jobs, artifacts, and private workers; do
    not mount Omni's controller or navigation.
14. **Projects and embedded Linux VME.** Transfer project/media-bin/timeline/
    preview/editor properties and render preflight against canonical revisions.
    Repair Production Tracks through explicit tested entry points.
15. **Detached VME.** Add the second view only after the embedded editor proves
    canonical state, bounded subscriptions, conflict resync, and deterministic
    disposal. Prove that closing the window does not cancel work.

### Operational depth and release qualification

16. **Shadow dashboard adapters.** Connect Observe first, then Evaluate,
    optional Training, Respond, Govern, and Investigate to real AR data and
    command authorities. Remove fixture labels only with live evidence.
17. **Cross-product browser and resource qualification.** Exercise long
    sessions, repeated workspace switching, large lists, cancellation, restart,
    hidden tabs, multiple windows, object-URL ownership, listener/timer cleanup,
    event gaps, and bounded memory. Perform accessibility and responsive visual
    review.
18. **Stable UI portable checkpoint.** Rebuild and relocate-qualify the Linux
    portable only after a deliberate stable UI milestone, not for every shell
    iteration. Reconfirm one Python, no default venv, one public 10190 ingress,
    clean Stop, and no owned survivor.

GPU/model execution and perceptual-output qualification can follow when the
hardware window is available. Their absence does not block deterministic UI
contracts, schema parity, lifecycle, job, cancellation, state, packaging, or
cleanup work.

## Completion rule

A donor capability is integrated only when users can reach it without knowing
the donor name or port; its exact variables, scope, progress, artifacts,
failure, recovery, and cleanup survive the transfer; remote clients retain the
corresponding authorized API; and long-running or multi-window use does not
multiply jobs, polling, mutable state, or memory.

> Preserve the power, erase the historical seams, and give every piece of state one explicit owner.

## 2026-08-30 implementation checkpoint: slice 8 complete

Ordered slice 8, selected-orchestrator Chat plus the read-only Work baseline,
is now implemented and real-browser-qualified. This addendum supersedes the
earlier reserved-state wording only for the exact controls below; it does not
mark the complete TQ surface mount-ready.

- `Chat > Chat` mounts one Conversation owned by exact capsule plus canonical
  orchestrator session. It reads the bounded H1 transcript, streams one exact
  Send request, reconciles canonical outcome, and provides explicit active or
  paused-turn Stop. Route switching is view lifecycle, not cancellation.
- `Work > Active` mounts one bounded page of validated Product State operation
  summaries with page-only counts, omissions, continuation, and health.
- `Work > Orchestrators` mounts the validated master/sub capsule hierarchy from
  the targeted supplemental provider, with bounded continuation and explicit
  missing-parent/partial truth.
- The ledger records seven exact/qualified TQ mappings: transcript, prompt,
  Send, Stop, existing Canvas, capsule hierarchy, and operation list. Seven of
  74 primary controls are qualified; `mount_ready` remains false.
- Object permissions, one public API, one shared Product State scheduler, one
  canonical transcript, bounded browser state, H2 cleanup, SQLite snapshot
  reads, and current-revision mailbox transitions remain AR-owned. No donor
  controller, store, poller, framework, or port was copied.
- Deterministic gates pass 180 backend/integration tests with one expected
  Windows symlink skip and 67/67 UI tests. The real Playwright replay passes 150
  provider events, visible processing beyond 128, exact Stop/cancellation, both
  Work mounts, process restart and canonical hydration without provider replay,
  desktop/mobile layouts, zero unexpected browser/HTTP errors, two clean
  shutdowns, and final port closure. Evidence filenames begin
  `2026-08-30-conversation-and-read-only-work` under `docs/qualification/`.

The ordered implementation sequence now advances to slice 9,
**Operations core**. Models remains slice 10 and must not be pulled forward.
Tell the user immediately before starting the next visual UI slice.
