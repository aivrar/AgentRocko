# Agent Rocko full UI integration and qualification handoff

Date: 2026-09-01

Status: source integration, focused adaptation gates, and final served
Playwright qualification complete

## Outcome

Agent Rocko now has one AR-owned, task-oriented browser interface over the
unified product authorities. All **53 declared workspace/tab routes** have a
concrete renderer; none falls through to the old reserved-panel renderer. The
result remains one product rather than four donor applications: one public
ingress on port 10190, one first-party application session/client, one product
state layer, one settings authority, one artifact/media authority, one
operation/resource plane, and one whole-product Stop.

The UI remains packaged HTML, CSS, and JavaScript. This tranche added no
frontend framework, Node product runtime, UI daemon, second public port,
second Python, default venv, model download, or automatic GPU/model work.

This report records current-source UI integration and its bounded served-browser
acceptance. It does **not** claim that every optional engine is installed, that
every preserved donor surface is whole-surface `mount_ready`, or that the
current source has been promoted into a new portable rootfs.

## Unified information architecture

The 53 mounted routes are grouped by user intent:

| Group | Workspace | Mounted route IDs | Count |
| --- | --- | --- | ---: |
| Start | Welcome | `welcome.start` | 1 |
| Start | Home | `home.overview` | 1 |
| Start | Chat | `chat.conversation`, `chat.canvas`, `chat.process`, `chat.team`, `chat.context`, `chat.artifacts`, `chat.evidence`, `chat.manage` | 8 |
| Start | Work | `work.active`, `work.orchestrators`, `work.workers`, `work.schedules`, `work.inbox`, `work.history` | 6 |
| Create | Create | `create.studio`, `create.speech`, `create.visual`, `create.audio`, `create.finish`, `create.workflows` | 6 |
| Create | Media | `media.library`, `media.player`, `media.lineage` | 3 |
| Create | Projects | `projects.all`, `projects.video`, `projects.deliverables` | 3 |
| System | Models | `models.library`, `models.install`, `models.load`, `models.loaded`, `models.routes`, `models.capacity`, `models.engines`, `models.playground` | 8 |
| System | Operations | `operations.overview`, `operations.observe`, `operations.evaluate`, `operations.training`, `operations.respond`, `operations.govern`, `operations.investigate` | 7 |
| System | API | `api.server`, `api.routes`, `api.clients`, `api.documentation` | 4 |
| System | Settings | `settings.general`, `settings.appearance`, `settings.intelligence`, `settings.creation`, `settings.system`, `settings.advanced` | 6 |
|  |  | **Total** | **53** |

Welcome remains dismissible and restorable. Master Rocko and every durable
sub-orchestrator retain separate capsule/session-keyed workspaces. Creator,
media, model, operation, API, and settings depth is progressively disclosed
inside this one navigation model; donor names do not become competing top-level
applications.

## Visual system and themes

Nine built-in themes project through the same semantic tokens and components:

1. Rocko Midnight (`midnight`)
2. Rocko Mono (`mono`)
3. Daylight Paper (`daylight`)
4. High Contrast (`contrast`)
5. Aurora Signal (`aurora`)
6. Deep Ocean (`ocean`)
7. Electric Plum (`plum`)
8. Warm Ember (`ember`)
9. Studio Sand (`sand`)

Theme, density, and motion remain independent durable settings. A theme changes
presentation only; it cannot change navigation, capability, permission, or
lifecycle semantics. Final cross-theme contrast and focus acceptance passed in
the bounded Playwright replay below.

## Chat, CEO orchestration, and governed effects

### Exact Chat approval

Conversation now handles a paused mediated tool call as an inspectable exact
approval rather than a generic waiting state. The UI displays the tool and
version, invocation and operation identity, role and selected skills, exact
arguments, and the invocation, definition, and catalog SHA-256 values. Approval
requires explicit confirmation, re-reads and revalidates the pending immutable
invocation, binds the approval to its exact pause and digest, and resumes the
same conversation request and prompt without replaying the first provider
turn. Synchronous duplicate activation is blocked. An uncertain response is
reconciled through status using the same identity; the UI does not invent or
repeat an effect.

### Master and sub-orchestrator controls

The selected capsule's eight Chat views now expose its real transcript,
Canvas, process/goal state, team and mailbox state, context/routing truth,
artifacts, evidence, grants, and lifecycle. Reviewed controls cover:

- explicit durable goal creation and legal goal transitions;
- typed managed-operation creation with a bounded worker/reviewer graph in
  which every worker requires direct independent-review coverage;
- execution of an exact durable operation plan with a reviewed concurrency
  bound, plus revision-checked pause, resume, steering, and cancellation;
- exact due-schedule dispatch using a decimal epoch-nanosecond observation and
  a bounded dispatch count, without rounding the authority value;
- child capsule creation within the parent's project/capability/depth grants;
- durable team creation/update and exact capsule messaging;
- legal capsule lifecycle transitions with exact terminal confirmation;
- operation detail and one owner-checked, reviewed cancellation path; and
- routing, permissions, receipts, logs, artifact and recovery context without
  exposing private worker endpoints.

Nothing creates a goal or sub-orchestrator automatically. The standing build
rule also remains unchanged: Codex must never create a persistent goal unless
the user explicitly asks.

Schedule definitions remain readable, but schedule writes are deliberately
withheld because the current epoch-nanosecond JSON-number contract cannot be
represented exactly by JavaScript. The UI refuses to round an authority value.
Work > History searches the permission-scoped archive and can recall one exact
selected hit. Recall is cross-checked against capsule, stream, sequence, event
type, event hash, payload hash, content hash, and receipt hash before content is
shown; a crossed or altered document fails closed.

### Self-awareness and self-building

Operations > Govern presents operational self-knowledge from the canonical
authorities: current build/runtime identity, unified capability domains,
implementation status/search, qualified skill routing, donor-feature
dispositions, optional-component truth, and self-build readiness.

The governed self-build workbench covers the current exact candidate chain:
gap assessment, sealed proposal, exact approval and candidate preparation,
candidate inspection, independent qualification, independent review,
promotion-readiness inspection, and reviewed guardian handoff. The browser
cannot promote, restart, or rewrite the running installation. It creates only
the path-free durable handoff consumed by the existing portable builder and
native guardian authority.

## Canvas, browser control, and shared-media handoffs

The selected orchestrator's Canvas is now a revision-safe editor for note,
artifact, document, and URL nodes. It supports bounded create/update/delete,
geometry and drag-end persistence, layers, names, viewport and selection,
edges, groups, group collapse, optimistic revision handling, and deterministic
mount cleanup. Its durable lifecycle exposes explicit archive, reactivation,
and exact-identity-confirmed deletion; an archived Canvas remains readable but
cannot be silently mutated. Canvas stores references and presentation state;
it never copies artifact bytes, project documents, transcripts, or operation
logs.

Artifact identity connects the same object across the owning Canvas, Media,
Create, and the Linux VME project. A selected Media artifact can be placed on
Canvas or prepared for VME registration; Canvas artifact nodes can return to
Media; browser screenshots become common artifacts and can be added to Canvas.

URL nodes use AR's bounded `browser.control` authority, not an arbitrary iframe
or a second browser service. The mounted panel supports owned session open and
close, public navigation or explicitly confirmed configured-private
navigation, semantic snapshot, confirmed reference interaction, artifact-backed
screenshot capture, and deterministic close on end, suspend, or disposal.

Document nodes retain exact identity and revision but are reference-only today:
there is no generic document-content application service. Unknown or
unsupported content remains visible through an honest fallback rather than
being silently discarded.

## Media Library, player, lineage, and finishing

Media now provides one artifact-native library, player, and exact-manifest
lineage view. The current integration includes:

- server-backed tag, collection, and pin-state filters with bounded paging and
  both artifact-inventory and curation-revision proof;
- clearly labelled page-local text and media-family filters;
- exact integrity verification through the artifact action authority;
- explicit unreferenced deletion using `delete:<artifact_id>`, with the server
  still refusing referenced artifacts;
- reviewed batch curation with exact per-artifact revision/change-token proof,
  one unchanged preview, and one idempotent apply;
- range-aware image/audio/video presentation and safe fallbacks;
- a bounded 512-bucket audio waveform read from the media-processing authority;
- direct artifact download, previous/next navigation within the loaded bounded
  page, image fit/zoom/rotate, retained loop and playback-speed state, video
  frame stepping, and capability-gated picture-in-picture;
- exact producer, operation, parent, manifest, curation, and technical facts;
- handoffs to Canvas and the VME editor by stable artifact ID; and
- abort and media cleanup on selection change, hidden view, suspend, disposal,
  and whole-product Stop.

Create > Audio Edit & Finish uses the shared typed media-effect authority and
immutable source artifacts. It does not revive the TTS donor's browser base64
history or a second output store. Audio Edit includes native play/pause/stop,
playhead and time readout, click and keyboard seeking, bounded pointer-drag or
Shift-key range selection, range readout, zoom/fit, and selection-to-cut,
trim, silence, fade-in, and fade-out actions over the same complete effect
chain.

Finish & Convert replaces ordinary raw-JSON entry with typed controls for
start/duration trim; fades, gain, loudness/true-peak/range, limiter,
high/low-pass, denoise, tempo/pitch preservation, compressor, and up to 16 EQ
bands; resize/fit, frame rate, sharpen, video denoise, brightness, contrast,
and saturation; container, audio/video codec, sample rate, channels, pixel
format; and CPU-thread, timeout, and replacement-duration policy. Mode and
codec rules invalidate stale analysis and remove transforms that cannot be
accepted. Bounded exact JSON remains an explicitly labelled Expert fallback,
not the ordinary workflow.

## Models and complete optional-component UI workflow

Models separates library definition, optional installation, model placement,
loaded instances, routes, capacity, engines, and direct Playground inference.
Reading a catalog, engine, or capacity page never starts a process, downloads a
file, reserves a GPU, or loads weights.

Models > Install now carries the complete browser workflow exposed by both
qualified lifecycle families:

- first-run catalog/state/update discovery, search, filters, exact blockers,
  estimates, licenses, shared-dependency reuse, and no-effect impact planning;
- component-pack review, explicit expensive-work confirmation, exact license
  acceptance, bounded HTTPS acquisition, reviewed installation, interrupted
  work recovery, installed-file verification, enable/disable, reference-aware
  removal, and acquisition cancellation;
- native-archive review, exact confirmed installation, no-effect removal plan,
  and exact confirmed release; and
- current revision, operation, transaction, digest, storage, acquisition,
  rollback/recovery, and terminal result presentation.

The UI is complete over the existing backend contract, not over imaginary
packages. A component whose lock, license, dependency graph, platform, or
qualification evidence is incomplete stays visibly blocked. Installation does
not imply model loading, and no action creates a venv or mutates the running
shared Python outside the reviewed immutable-rootfs lifecycle.

Models > Load & Place exposes reviewed local-route preflight and exact
vLLM/llama.cpp typed controls without arbitrary flags or paths. Loaded, Routes,
Capacity, Engines, and Playground keep definition/install/load/route/request
state distinct and use explicit refresh or explicit effect controls rather than
donor pollers.

## Unified creator controls

### TTS and speech

Create > Speech derives ordinary and engine-specific inputs from the qualified
TTS catalog, preserving conditional fields rather than hard-coding a shortened
generic form. It covers request preflight and submission, saved voice inspect/
select/import/rename/delete/audio-import/transcribe, exact inline engine-style
cue insertion, bounded job paging and filters, chunk edit/rerun, finals/archive
import, recovery/deletion, compatibility-project list/detail/ZIP-import/delete,
exact operation status and cancellation, shared artifact transcription, and
reviewed TTS worker load/scale/unload. Optional Whisper and engine packs remain
honest readiness gates.

### Omni

Image & Video and Music & Audio use the one Omni catalog and exact engine/mode
schemas. Generation targets the selected exact generic worker ID where the
engine family requires one. The UI covers worker start/status/load/unload/stop,
MiniMax's separate singleton load/status/confirmed-unload lifecycle, no-effect
request checking, generation, exact operation status/events/recovery/cancel,
artifact inputs, and common-CAS outputs. Ordinary worker launch includes typed
single/auto placement, exact primary and eligible GPU identities, reserve
budgets, bounded CPU offload, precision/variant/port, and explicit trust policy,
with Expert placement JSON only for manual depth. Exact invocation abort and
ACE-Step installed-LoRA list/attach/detach controls retain worker identity and
confirmation. The UI does not infer that a cataloged or source-preserved
engine has qualified weights.

### ComfyUI

Create > Workflows provides saved workflow list/search/get/save/events/delete,
API-graph editing plus a bounded visual DAG, scalar materialization, static or
live analysis, exact node/model requirements, execution-readiness truth,
artifact-native PNG input bindings, explicit submit, status/events/history,
cancellation, and common-artifact outputs. Analyze-before-run remains visible.
The private supervisor launch path is also typed for instance identity, private
port, CPU-memory reservation, VRAM mode, precision, preview method, pinned-
memory policy, and up to 16 exact GPU UUID/budget reservations. Review remains
effect-free, Start consumes the unchanged reviewed configuration, Stop is
instance-scoped, and Stop All requires exact confirmation. Expert launch JSON
is retained only as an exact advanced fallback. The raw private Comfy listener
is not exposed, and the native Comfy canvas is not falsely represented as a
qualified same-origin editor.

### VME creator services

The VME creator controls share the same artifact and operation plane. They
include recipe/style-driven audio composition with no-effect preflight,
artifact-native beat analysis with focus/sensitivity/interval/bounds and
status/events/recovery/cancel, and shared TTS transcription into revision-
checked VME subtitle clips. These actions accept artifact identities rather
than donor filesystem paths.

## Linux VME project editor and detachment

Projects > Video Editor is a coherent Linux-only workspace over one canonical
project revision. The separate Windows VME remains excluded. The editor mounts
project discovery/create/delete, media bin and Media handoff, preview,
timeline/clip selection, event reading, guided commands, exact JSON inspection,
project replacement, render preflight/submit/status/events/recovery/cancel, and
deliverable handoff.

The visual timeline provides a frame-bounded playhead slider and readout,
click-to-seek rails, native preview synchronization, zoom/fit, clip selection,
and drag/drop that prepares (but never silently applies) a typed `move_clip`
command. The selected-clip inspector exposes ordinary timeline-start, track,
duration, trim/in-point, volume, text, and placeholder-safe edits through the
same preview/apply authority. Local media ingress is explicitly size-bounded,
SHA-256 verified, and registered through the shared artifact authority;
subtitle import accepts bounded SRT plus track/offset/replace controls. The
artifact-based production builder provides title, named-project identity,
ordered image/video shots, bounded durations, effect-free preview, and exact
create. Render operation identity remains editable for status, events,
recovery, and explicit cancellation.

The guided command editor covers all 18 command types exposed by the current
typed VME timeline authority:

1. `register_artifact`
2. `remove_media`
3. `insert_artifact_clip`
4. `add_track`
5. `update_track`
6. `remove_track`
7. `add_clip`
8. `update_clip`
9. `move_clip`
10. `remove_clip`
11. `resolve_placeholder`
12. `add_transition`
13. `update_transition`
14. `remove_transition`
15. `replace_timeline`
16. `set_output`
17. `set_subtitle_clips`
18. `compound`

Ordinary fields generate the same exact JSON shown in the Expert inspector.
Preview is mandatory before Apply; any change invalidates the preview and its
revision proof. Advanced clip/track/transition/timeline dictionaries remain
available through bounded exact JSON instead of being truncated by the guided
form.

Detach opens the same project through `vme_project` identity on the same AR
origin. Embedded and detached windows read and mutate the canonical revision;
they do not copy the project, timeline, render queue, or media. Closing or
detaching a view never cancels a render. Only the exact render Cancel action
changes operation state.

## Operations, API, and Settings

Work and Operations now mount finite views for active operations, orchestrator
ownership, workers/review, schedules, inbox, history, product overview,
resources/routes/components, evaluation evidence, optional training truth,
incident evidence, governance/self-build, and sanitized logs. Fixture-backed
shadow-dashboard data is never labelled live; unavailable collectors remain
explicit.

API mounts server identity/topology, searchable capability/routes, current
client authorization boundaries, generated OpenAPI/schemas/examples, and
reference-client guidance. It exposes the one AR service contract without
showing reusable credentials or private worker ports. Unsupported credential
creation/revocation remains read-only documentation rather than a fake control.

Settings mounts all six destinations and displays only keys and component
truth actually declared by the Settings and component authorities. Reusable
policy remains separate from per-job creator inputs, live model/component
effects, and project edits.

## Lifecycle, performance, and resource rules

The integrated UI preserves these acceptance rules:

- one shared first-party application client and Product State scheduler;
- one shared read coordinator permitting at most six active GETs and at most
  one active read per normalized capability path, with a bounded queue and
  caller-owned cancellation rather than route-specific request floods;
- no route-owned unbounded poller or competing durable state store;
- bounded pages, streams, JSON, media reads, graph projections, waveforms, and
  hot workspace handles;
- one in-flight action guard where duplicate effects would be unsafe;
- stale-result epochs/revision checks so an old request cannot replace a newer
  selection or project;
- hidden-view suspension and explicit ownership of requests, listeners,
  timers, media elements, object URLs, browser sessions, and detached views;
- suspension clears transient busy state before authoritative reload; preview
  cleanup owns only preview media, curation owns its separate controller, and
  reused native players retain loop/rate truth across redraws;
- no automatic install, update, model load, creator generation, render, or
  browser navigation during discovery or final navigation qualification;
- exact action identity, confirmation, durable status, cancellation scope,
  recovery, artifacts, and cleanup instead of anonymous spinners; and
- whole-product Stop closes admission, aborts UI-owned work, invokes the one AR
  shutdown owner, and must be followed by exact listener/process/survivor
  checks.

Development and qualification processes must be captured by exact handle/PID,
have bounded waits and unconditional cleanup, and never use broad command-text
matching or WSL-wide shutdown as a shortcut.

## Honest current backend limits

- The final optional Linux product browser pack remains
  `pending_ar_qualification`. Development-host Playwright 1.58.0 is distinct
  from the planned exact Playwright 1.60 Linux wheel/browser payload and
  fresh-rootfs lifecycle proof.
- Canvas document nodes are reference-only until a generic document-content
  application service exists; arbitrary iframe embedding stays forbidden.
- Remote Hugging Face repository search/browsing and shared remote model
  download jobs are not exposed by the current unified model contract. Models
  Library reports this instead of simulating the donor Hub.
- Many TTS, Omni, Comfy, browser, and inference component entries remain
  optional, blocked, pending, or uninstalled. Mounted control coverage is not
  weighted-engine qualification or perceptual evidence.
- Comfy's raw private/native canvas is not mounted. The qualified AR surface is
  the API-graph/catalog/analyze/submit lifecycle described above.
- The 18-command VME editor represents the current typed timeline authority.
  Donor-only editing verbs or effect modes without a current exact backend
  contract are not fabricated; advanced accepted document data remains
  available through the bounded Expert path and unsupported data fails closed.
- Schedule mutation is withheld until its nanosecond time contract can be
  represented exactly in the browser. Capsule clone/export and unsupported API
  credential mutation are likewise not invented.
- Self-build handoff does not promote the running product; installed-product
  replacement and rollback remain native-guardian decisions.
- All 53 AR routes being mounted is separate from whole-donor-surface
  `mount_ready` status in the control-transfer ledger. Preserved-only and
  unqualified donor behavior remains visible as unavailable rather than being
  claimed complete.
- Current-source UI integration is newer than the retained qualified portable
  baseline. Per the user's standing rule, no clean-room portable rebuild is
  inserted into active UI development.

## Verification record

| Gate | Current result | What it proves |
| --- | --- | --- |
| UI Node adaptation suite | **219/219 passed** | Strict clients, view models, renderers, exact request shaping, stale-state rejection, and lifecycle disposal across the integrated UI modules |
| Focused Python UI/application suite | **68/68 passed** | First-party scopes, served assets/routes, application-service wiring, and current Python-side UI contracts |
| Full served Playwright replay | **PASS (exit 0)** | The real served product passed the bounded route, theme, safe-control, churn, diagnostics, and shutdown qualification below |

The deterministic counts above are adaptation evidence, not substitutes for
rendered browser inspection.

### Final served Playwright evidence

Driver: `tests/browser/qualify_full_ui.py`

Runtime: direct Python **3.13.11** with **no venv**, Playwright **1.58.0**, and
Chromium **145.0.7632.6**.

Authoritative results:

- Playwright exited **0**.
- All **53/53 routes** passed at each desktop application viewport:
  **1440 x 900**, **1024 x 768**, and **760 x 800**, for **159/159** route
  projections.
- All **nine themes** passed the bounded contrast/focus sweep.
- The desktop safe-control matrix completed **37 actions** with **zero
  effectful workload actions**.
- Rapid churn completed 12 primary-navigation clicks, 15 Operations-tab
  clicks, 6 Create-tab clicks, 5 Media-tab clicks, and 26 Media-local-tab
  clicks without multiple active tabs, reserved-panel fallback, or overflow.
- At all three viewports, console errors, page errors, unexpected request
  failures, bad HTTP responses, and horizontal-overflow findings were each
  **zero**.
- Disabled Speech and Omni surfaces stayed in readiness state and made **zero**
  invalid TTS, Omni-action, or Omni-generation calls.
- Whole-product Stop left **0 process survivors** and **0 cgroup survivors**;
  the browser closed, port **10190** closed, isolated qualification state was
  removed, and source hashes before and after the replay were identical.
- Root independently inspected all three screenshots and found them clean.

Official evidence:

- [Live qualification JSON](../qualification/2026-09-01-full-unified-ui-live.json)
  -- SHA-256 `f6bf870f81fffba0b9d70709f8953d23697bbe1f0a068b3d1cd7f80fd9f216e5`
- [Desktop screenshot](../qualification/2026-09-01-full-unified-ui-desktop.png)
  -- SHA-256 `c6aa2e3f76da867c7a5141e9c5d47381c5e399a75412dd0d78e8806b7be20352`
- [Compact screenshot](../qualification/2026-09-01-full-unified-ui-compact.png)
  -- SHA-256 `0ca2e3ef12833a98737f8c9bd36609a9c5b2b0a4d7a0653186459929530f8b45`
- [Narrow screenshot](../qualification/2026-09-01-full-unified-ui-narrow.png)
  -- SHA-256 `3de359452b2c1b4a964975c9190ca03f8943a159554038e242c9c2ee4a9ef079`
- [Qualification server log](../qualification/2026-09-01-full-unified-ui-server.log)
  -- SHA-256 `4171b1bed41baf464b271e4f239334d1f9d0696a6b6cff943ba1a632356aa216`

The replay deliberately does not click install, download, model-load,
generation, render, or browser-navigation effects. It qualifies normal,
compact, and narrow desktop application windows; it does not claim phone/mobile
support. It also does not claim GPU, model-load, generation, render, or
perceptual testing. Future browser replays should repair and rerun only an exact
affected defect before repeating this bounded final gate; do not expand it into
a combinatorial theme-by-route-by-viewport campaign.

## Continuation rules

- Preserve the dirty tree and current source as authority; do not reset or
  overwrite unrelated work.
- Speed is King; Quality is God. Use focused adaptation checks and one bounded
  final Playwright sweep, not repeated donor or portable requalification.
- No fancy precarious voodoo code: keep explicit contracts, owners, bounds,
  confirmations, revisions, and fail-closed outcomes.
- Never create a persistent goal unless the user explicitly asks.
- Remain in UI scope until the current UI milestone and its browser evidence
  close. Broader GPU/model/perceptual testing and portable promotion are later
  deliberate operations.
- Own and reap every server, browser, decoder, worker, and helper process
  started for qualification; verify no exact survivor or listener remains.
