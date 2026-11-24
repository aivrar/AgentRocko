# Agent Rocko donor-parity integration tranche

Date: 2026-08-30

## Directive and scope

This tranche continues the unified Linux Agent Rocko build from the current
verified source. The four Linux donors are TQ, Omni, TTS, and the Linux VME
video editor. VME's separate Windows build remains out of scope.

The donors are treated as extensively developed and tested inputs. Work here
tests the changed AR seam: singular authority, typed contract, dependency
sharing, H1/H2 ownership, CAS artifacts, approval, shutdown, and production
composition. It does not repeatedly requalify unchanged donor behavior.

The product invariants remain:

- one directly installed CPython 3.14.7 product runtime, with no default venv;
- compatible dependencies shared once and heavyweight/conflicting material in
  explicit optional qualified packs;
- one authenticated public ingress on port 10190;
- private contained workers only where a direct in-process call is unsuitable;
- one exact owned shutdown path and no detached development/test processes;
- no UI work in this tranche.

## Audit truth that started this tranche

The preserved donor source is current, but preservation was being counted too
optimistically in several older ledgers. The material integration gaps were:

1. TQ specialist routes declared roles and skills that could not see their
   matching production tools.
2. `models.fleet` mixed observational and effectful actions behind one tool
   classified as read-only.
3. Inference-team adoption recorded model route references in its plan but did
   not bind those routes to capsule execution.
4. VME accepted GPU, AI-upscale, and interpolation controls that its current
   compiler silently reduced to CPU/Lanczos behavior.
5. Normal VME media ingestion, broader effects/keyframes/subtitles/beats, and
   the FluidSynth audio subset remain incomplete.
6. TTS's main backend is substantially adapted, but TTS/Omni/Comfy first-run
   optional pack acquisition is not yet self-serving.
7. Eleven generic Omni engine families have real shared supervision and typed
   invocation, contrary to older ledgers, but their granular optional packs
   and representative weighted qualification are still absent.
8. Several already-transferred ACE-Step routes and LoRA controls were not
   reachable through AR's typed application boundary.
9. Comfy donor placement, reusable workflow, preview, model/custom-node, and
   asset-requirement behaviors remain explicit follow-on work.

## Completed integration repairs

### Exact read/effect mediation

`models.fleet` now has separate mediated projections. Observational actions
remain on `application.models.fleet`; `load`, `route_release`, `team_apply`, and
`team_release` are accepted only by the approval-bearing
`application.models.fleet.effects` tool. Each handler rejects an action outside
its exact projection, so a model-supplied `confirmed` field cannot substitute
for mediated approval.

`browser.control` now follows the same fail-closed mixed-action rule. Generic
master access receives read and effect projections. A browser specialist gets
only `application.browser.control.observe`, limited to `status` and
owner-scoped `session.list`, and must possess exactly `browser.control`,
`tool.invoke`, and the `browser.control` skill. Other specialists do not see
that projection. Recursive browser mutations remain unavailable until durable
approval pause/resume exists.

### Exact route-bound capsule execution

Inference-team adoption now persists each role capsule's exact
`model_route_ref`, and both ordinary chat and recursive worker/reviewer
dispatch resolve that route at the moment of execution. Canonical fixed worker
and reviewer routes use their exact harness executors. Dynamic local routes
resolve through the singular inference-fleet owner and bind the expected worker
generation and configuration hash before inference.

Missing ownership, generation/configuration drift, unhealthy state, and
nonblocking capacity exhaustion fail closed. A route-bound capsule never uses
the global bootstrap worker or reviewer as a substitute. Capsules without a
route reference retain the existing bootstrap behavior, and schema-v1 graph
snapshots written before this field existed remain readable as explicitly
unbound. The production CLI injects this singular resolver into the
orchestrator fabric; no second route registry or endpoint projection was added.

Dynamic route binding performs no health I/O. Its returned executor makes one
execution-time health check outside the fleet-wide lifecycle lock, then
rechecks generation, configuration, publication, and nonblocking capacity
under the lock before taking a slot. Slow private health transport therefore
does not serialize unrelated route or lifecycle work, while a route change
during the probe still fails closed.

### Dynamic route capacity truth

The aggregate `models.fleet?action=status` read plane now joins dynamic local
routes to the singular inference-fleet manager's exact active-invocation
counter. Each matched route reports active and immediately available capacity,
explicit zero queued requests, and `queueing_enabled: false`; saturation still
fails immediately at the existing nonblocking gate.

This projection performs no health probe, starts nothing, and includes no
private endpoint. It never inspects semaphore internals or guesses occupancy
from a process state. Contradictory occupancy, capacity, publication, or queue
claims fail closed. Fixed bootstrap-harness route occupancy, private-worker
internal queue pressure, and the global scheduler waiting queue remain honest
partial-parity gaps.

### Truthful VME output capability

VME preflight and FFmpeg compilation now share one output-mode qualification
function. Current qualified execution is CPU output, CPU scaling, and no frame
interpolation. `auto` resolves truthfully to those modes. Explicit GPU, AI
scaling, RIFE, minterpolate, or unknown values fail before media probing or
compiler execution; the public preflight reports requested versus effective
modes and never implies that an absent external stage will run.

### ACE-Step advanced operation transfer

The existing transferred worker routes are now included in the generic Omni
runtime matrix, strict engine catalog, path-free public schemas, durable Omni
generation boundary, and private-route allowlist:

- `lyric2vocal`;
- `text2samples`;
- `create_sample`;
- `format_sample`;
- `understand`.

Requests are closed typed objects. Private paths and raw private base64 are not
accepted. Audio-producing results continue through the AR CAS importer;
metadata-only LM helper results remain bounded path-free JSON.

ACE-Step LoRA list, attach, and detach are now owned by the exact loaded worker.
Names, multipliers, optional safetensors basenames, response fields, and stack
size are bounded. Attach/detach renew the existing H2 lease, serialize against
inference, require exact remote confirmations, emit content-safe durable log
events, and expose neither a filesystem path nor a private endpoint. These
controls operate only on already-installed LoRA content; they do not pretend
that a still-missing qualified ACE-Step pack lock or model payload exists.

### Planning-truth correction

The creative transfer ledger and Omni source-transfer status now distinguish
the production-composed generic supervisor/typed invocation boundary from the
still-pending optional packs and weighted evidence. Historical statements that
all eleven non-MiniMax supervisors were missing no longer drive current work.

### Qualified optional-pack acquisition foundation

The live product now composes one general component-pack acquisition authority
from its existing H2 broker, `component_download` resource profile, operation
log, and shared content-addressed cache. Only an exact current reviewed bundle
can authorize work. Sources are credential-free HTTPS on lock-derived hosts;
bytes and SHA-256 identities are exact; multi-file bundles deduplicate by
content; writes are temporary, fsynced, atomically committed, and reverified.

Acquisition is distinct from install and activation. It performs no Python
mutation, donor execution, model load, or GPU work. Explicit confirmation and
license hashes remain required. Cancellation and request deadlines propagate
through cache verification, each file, bounded HTTPS chunks, and the final
pre-commit fence. The single H2 activity is always stopped/released, including
mid-stream cancellation. Empty lock inventory reports infrastructure ready
with zero qualified packs instead of claiming that a creative engine is
installable. Exact TTS, Omni-family, ACE-Step, Audio Lab, and Comfy locks remain
real follow-on work.

### VME ingress and render-resource repair

The existing authenticated `vme.timeline` capability now accepts a strict
inline media-ingestion action. It verifies canonical base64, declared byte
count, SHA-256, an allowed MIME family, and a matching file signature before
putting immutable bytes in AR CAS and registering the artifact through the
existing revision/event/reference authority. It accepts no filesystem path or
URL and returns only identities/metadata. The decoded limit is 5 MiB under the
existing 8 MiB JSON request ceiling; this is useful bounded ingress, not a
false claim that large video upload is solved. Large remote assets still need a
separate resumable artifact-ingress boundary or must already exist in CAS.

VME preflight and execution now inspect only media identities actually used by
non-text timeline clips. Unused reusable media-bin entries cause no CAS verify
or FFprobe work. Repeated references reuse probe results, while exact compiler
path/probe keysets remain fail-closed. Text-only canvas projects correctly use
zero source probes; audio-only timelines remain invalid. If the render itself
fails and recording its terminal state also fails, AR preserves the original
error and durably emits a content-safe CRITICAL uncertain-state event rather
than swallowing the second failure.

## Focused verification so far

- application-service mediation and registry contracts: 21 passing tests for
  the initial read/effect repair, followed by 5 passing specialist projection
  tests; Ruff clean;
- VME shared preflight/compiler truth: 54 passing tests; Ruff clean; no FFmpeg,
  media, GPU, or external process launched for the repair;
- Omni runtime, application service, engine catalog, ACE schemas, LoRA
  ownership, H1/H2 lifecycle, and exact cleanup: 36 passing focused tests;
  Ruff clean;
- component-pack acquisition, H2 composition, lifecycle, cancellation, and
  services: 55 passing focused tests; Ruff clean; fake transport only;
- combined VME compiler, render runtime, inline ingestion, and CAS adaptation:
  83 passing focused tests; Ruff clean; no real FFmpeg/GPU process.
- route-bound capsule persistence, fixed and dynamic resolution, ordinary and
  recursive dispatch, generation/configuration/health/nonblocking-capacity
  fencing, no-fallback behavior, and CLI composition: 25 passing focused
  tests; no model or GPU execution.
- dynamic local-route active/available/zero-queue status, contradiction
  rejection, and application-service composition: 12 passing focused tests;
  Ruff clean; blocking fake adapter only and no child process.
- one-probe route execution and fleet-lock concurrency: the exact dynamic
  route/resolver subset passed 14 focused tests; a paused fake health method
  left the lifecycle lock available and no provider/process/GPU work ran.

The one fake Omni worker used by focused lifecycle tests was owned by its exact
test handle and the assertions verified its containment record, H2 lease, and
cleanup terminal state. No model weights, GPU workload, WSL distro, donor
daemon, second Python, venv, new public listener, or UI were started.

## Remaining prioritized donor parity

The next high-value work remains:

1. create exact granular component/weight/custom-node locks for TTS, each Omni
   family, ACE-Step/Audio Lab, and Comfy, after adapting each against the one
   shared Python dependency graph;
2. add durable recursive approval pause/resume before any specialist effectful
   tool is exposed;
3. production-compose bounded web fetch and reviewed publication, then map
   qualified profile/skill packages into deterministic routing;
4. adapt Comfy placement and reusable workflow/asset behavior without reviving
   the donor gateway;
5. continue VME effects/keyframes, subtitle/beat sources, large resumable
   artifact ingress, cancellable audio generation, and the qualified
   FluidSynth pack;
6. adapt Audio Lab ranked fanout through AR durable operations, H2, CAS, and the
   existing CLAP worker rather than its retired donor gateway;
7. map the broader preserved browser/tool catalog in small reviewed capability
   families instead of importing 239 tools as an unbounded block.

This is a real source integration checkpoint, not a claim that all optional
models or the portable artifact are already qualified or rebuilt.

## Superseding continuation checkpoint: adaptation-seam closure

This section records the later continuation of the same tranche and
supersedes the earlier subtitle, component-pack, and VME recovery gaps above.

### VME subtitle and media transaction completion

`vme.timeline` now imports one strict bounded inline SRT document or explicit
cue array as deterministic ordinary text clips. It accepts no path or URL,
supports scoped reversible replacement on one text track, preserves unrelated
titles/captions, shares the normal cancellation/revision/idempotency/event
authorities, and compiles through the production text-only FFmpeg path. Audio
transcription/timing generation, ASS/VTT-specific semantics, and arbitrary
sidecar attachment remain later typed features rather than hidden file access.

Inline media/project retention is now transactionally fenced around the
project recovery marker. The artifact store can atomically report whether an
exact immutable reference was newly created. A save failure removes only this
attempt's provisional references; a pre-existing exact reference is retained.
If an atomic project replacement became visible before its final durability
step reported failure, AR preserves the marker and references, and exact replay
finishes the existing command rather than duplicating or hiding media.
Unreadable marker state preserves references and emits content-safe
indeterminate evidence instead of guessing that deletion is safe.

### VME render ownership and persistence point of no return

Fresh execution and recovery both reload the durable revision while claiming
the runtime's active slot. A stale reserved/planned snapshot cannot perform
artifact verification, probe, or process work after inactive cancellation or
another recovery changed it. Every recovery probe has a durable monotonically
increasing attempt identity, preventing H2 request reuse.

Cancellation during recovery probe or before output CAS commit durably records
`cancelled` and discards temporary output. Output CAS commit is the explicit
point of no return: later cancellation cannot hide a committed artifact, and a
receipt/reference/terminal failure after that fence becomes `indeterminate`
with recoverable output preserved. Successful or failing recovery always
releases the active entry; safe output/work cleanup cannot mask the primary
result and logs only content-safe target hashes/error types. Standalone
analysis now propagates request cancellation/deadlines through CAS
verification and returns the typed request-stop error.

### Component-pack integrity, bounds, sharing, and acquisition

Install/update/release now rederive current reviewed truth before effects.
Stale same-version reviews, changed files/locks/licenses, a reserved
case-insensitive `pack-manifest.json`, malformed installed manifests, changed
CAS identities/references, and tampered update/release backups all fail before
unrelated state or data is removed. License acceptance must equal the exact
current reviewed license identities.

The pack driver no longer inherits the unrelated generic 256 MiB/4,096-file
tree limit. Its streaming verifier derives exact bytes and 4,096 reviewed files
plus the generated manifest from the lock. Compact lock/manifest-derived
receipts keep maximum-valid inventories far below the unchanged 2 MiB generic
journal limit. Qualification, source, MIME, executable, and projection truth
live in the installed pack manifest, allowing exact bytes already present in
the global CAS under another donor's metadata to be verified and adopted.

Mode-specific canonical projections are immutable and may be hardlinked into
many pack views without chmod coupling to the CAS inode. Filesystems that
cannot provide that relationship use an explicit isolated-copy fallback.
Review and result truth report logical bytes, unique CAS/projection bytes,
actual isolated copies, and best/worst disk requirements; installation checks
free space before effects and again before an unexpected copy fallback. The
safe acquisition cache, global CAS, and mode-isolated projection remain
separate lifecycle layers, but there is no longer one full view copy per pack.

HTTPS acquisition now uses public `http.client` connection/socket controls,
absolute-deadline-aware timeouts, and `HTTPResponse.read1()` cadence. A stalled
or trickling read therefore reaches a bounded cancellation/deadline point and
the connection closes before H2 release. Only strictly named, old, regular
AR-owned `.downloads` partials are swept under the acquisition locks; fresh,
unrelated, directory, symlink, and junction entries are preserved. Current
partials are removed on every failed attempt, and lock-order review found no
reverse acquisition/install/H2 cycle.

### Exact TTS donor-regression transfer

The three previously preserved-only TTS regression files now have seven
AR-owned behavioral proofs: recorded sidecar selection, job-directory
confinement, VibeVoice speaker-boundary/prefix retention, Dia active-speaker
prefix retention, VoxCPM2 voice-design prefix retention, and one idempotent
whole-distro shutdown ordering proof that stops TTS supervision before exactly
one graceful gateway shutdown. The donor tests/bridge were never imported or
executed. Live TTS code already satisfied these behaviors, so no second
gateway or production patch was needed. Their exact disposition is now
`superseded_by_unified_ar`; the broad TTS runtime remains honestly partial.

### Deterministic VME manual-BPM color-effect extension

The existing AR-owned manual-grid reactor compiler now binds four additional
expression-safe donor targets: brightness/contrast, exposure, saturation, and
hue shift. It emits only fixed compiler-owned FFmpeg grammar from validated
numeric envelopes, combines repeated targets in deterministic context order,
and retains the existing per-clip/global fanout and expression limits. The
`soft_pulse`, `kick_flash`, and `kick_punch_zoom` presets are accepted whole
because every target they contain is qualified; presets containing any
remaining unsupported target still fail closed rather than being weakened.

This extension uses the existing `vme.timeline` revision, idempotency, inverse,
and ordered-event authority and the same production `vme.render` compiler. It
adds no process, job owner, port, dependency, cache, filesystem input, model,
or GPU path. Audio-derived sources, temporal/synthetic effects, patterned or
animated backgrounds, and all other unqualified effect/background targets
remain explicit gaps. The focused pure compiler proof passed 54 tests with the
one native CPU render intentionally deselected; the timeline-authority seam and
two exact donor-ledger suites also passed.

### Verification and current generated truth

- one combined adaptation suite passed **247 tests with one intentional skip**
  across component packs/acquisition/transactions/application/CLI, artifact
  CAS/inventory/lineage, VME application/render/compiler/subtitles/projects/
  production/audio, exact TTS donor regressions, and donor/harness ledgers;
- after mechanical formatting, the highest-risk pack/acquisition/VME-render/
  TTS subset passed **50 tests** again;
- generated native API validation passed **8 tests**;
- focused Ruff checks and formatting checks are clean, and touched production
  modules compile;
- current generated truth is **48 capabilities, 48 OpenAPI paths, 56 examples,
  and 107 schemas** on the same public server `127.0.0.1:10190`.

No UI work, donor daemon, model load/download, GPU job, WSL distro, second
Python, venv, or new listener was started. The exact post-test process audit
found no Python, FFmpeg, or FFprobe survivor.

A later workstation audit observed a separately launched
`research_llama qualify-dspark-lifecycle` process targeting
`linbox-TQ_Server`/port 18181 and an associated `vmmem` allocation of about
6.2 GB. It started after the clean AR-owned survivor check, is not part of this
tranche, and was not stopped or modified. Do not attribute it to Agent Rocko
or kill it through AR's cleanup path.

### Honest remaining boundary

The lifecycle is ready for concrete donor locks, but exact flattened TTS,
Omni-family, ACE-Step/Audio Lab, Comfy model/custom-node, and shared Python
graph locks still need to be authored and reviewed before those optional
weights can be offered as installable. Representative weighted qualification
is also still pending. Advanced VME audio-derived beats/transcription/effects,
broader Comfy reusable-workflow/asset behavior, remaining Omni/TTS semantic
details, recursive approval pause/resume, and the explicitly reported fixed
harness/private-worker/global-scheduler occupancy dimensions remain bounded
next tranches. This checkpoint does not overclaim those features or the final
portable artifact.

### Reusable Comfy workflow catalog and static asset seam

AR now production-composes one bounded subset of Omni's retained
`routers/workflows.py` and `routers/assets.py` behavior without reviving the
donor gateway. Authenticated callers use the existing `comfy.workflows` route
for `catalog_list`, `catalog_get`, `catalog_save`, `catalog_events`, and
`catalog_delete`. Catalog creation uses expected revision zero; updates require
the exact current revision and an idempotency key; deletion requires the exact
`delete:<workflow_id>:<revision>` confirmation. Selectors are opaque IDs, not
paths.

Each graph is validated as a bounded Comfy API graph before any effect. Its
canonical bytes live in the singular `ProductArtifactStore` CAS, including
safe reuse when another AR domain already owns immutable metadata for the exact
same bytes. A dedicated durable job-document store owns only catalog metadata,
generation, revision, event, idempotency, and CAS-reference truth. New CAS
retention is established before a metadata commit; a stale/racing commit
releases only its own uncommitted reference; committed replacement or deletion
releases the prior catalog reference without allowing cleanup/log failure to
mask durable truth.

The new-reference/document-commit boundary is now guarded by a separate
FULL-synchronous SQLite intent journal derived at the catalog authority. Each
hashed row binds the exact workflow, expected/target revisions, document hash,
command, artifact and fixed `comfy-workflow:` owner. One journal writer fence
serializes recovery with save/delete mutation. Startup preserves or restores a
reference proven committed by current/history truth and removes only the exact
owner-validated reference proven uncommitted. Interrupted reconciliation is
idempotent; no CAS-prefix scan or blob deletion occurs.

The same intent carries a nullable exact new reference and nullable exact prior
release reference. Update intent resolution follows prior-reference release;
delete is journaled before its tombstone and resolves only after exact release.
Recovery therefore also finishes interruption after an update/delete document
commit and after an exact removal whose journal resolution was interrupted.
The reference named by the current active document is never removed.

Static discovery reports exact node classes and recognized safe model-reference
inputs without contacting Comfy or claiming installation. Full workflow reads
integrity-verify CAS once before bounded delivery. List rows deliberately omit
graphs and requirement arrays and expose counts, preventing a 100-entry page
from multiplying graph metadata. Save admission also proves that the complete
entry plus graph fits below the existing application-service response ceiling.

The exact donor ledger now splits these two router files into one
`adapted_partial` group. UI-format conversion, template/package crawling,
installed-model directory scanning, download/install/delete, placement,
parameterized runs, and all donor preview streaming remain explicit gaps. No
Comfy process, donor daemon, network request, model, GPU, WSL distro, second
Python, venv, listener, or UI was started.

Focused evidence includes **19 passing catalog/recovery tests**. The bounded
aggregate gate passes **139 tests** across those cases, existing Comfy
runtime/resources/private API/contracts, exact donor dispositions, generated
API, both production CLI serve-composition paths, and product CAS
artifact/inventory/lineage behavior. The eight recovery cases cover power-loss
stages, exact replay, owner conflict, concurrency, and post-commit update/delete
release.
Ruff and compilation are clean. Generated API truth remains 48 capabilities
and paths, with **57 examples** and 107 schemas on port 10190.

## Superseding four-donor CPU-only integration checkpoint

This checkpoint records the combined result after the fixed TQ harness route,
TTS planning, VME deterministic-effect, and Omni/Comfy reusable-workflow
slices were reviewed together. It supersedes the older fixed-route and broad
TTS-planning gaps above; it does not supersede the remaining private-worker,
global-scheduler, optional-pack, or weighted-qualification gaps.

### TQ fixed harness route truth

The singular H1 model-harness runtime now owns endpoint-free active invocation
counts for its fixed worker and reviewer routes. Counts cover ordinary,
recursive-borrowed, and mediated callback execution and release in `finally`
on success, failure, cancellation, and shutdown. Route identity is pinned for
increment/decrement, and worker/reviewer routes that would collapse to the same
provider/origin/model observation key are rejected rather than reported
ambiguously. `models.fleet?action=status` joins those live counts with declared
capacity and reports available capacity, explicit non-queueing truth, and
shutdown acceptance without probing a provider or exposing its endpoint.

The TQ required-tool semantic projection now reports **15 of 21** target tool
semantics as production-composed equivalents and **6** as explicit gaps. The
remaining six include three partial semantics, the reviewed-publication
implementation that is not normally composed, and the intentionally rejected
generic skill executor plus intentionally retired workspace multiplexer.
Private-worker internal queue pressure and the global scheduler waiting queue
remain absent from aggregate fleet status.

### TTS singular static/live planning authority

AR now has one pure-Python model-aware synthesis plan for all 19 retained TTS
models. It preserves donor chunk limits and the VibeVoice, Dia, and VoxCPM2
speaker/design-prefix rules, projects effective defaults and bounded estimates,
and rejects private path/raw-audio fields. Dry-run works without starting the
private gateway, while live submit executes the same complete plan before
runtime lookup, durable reservation, or private HTTP.

The public `voice` boundary now accepts only a trimmed public voice identifier,
uploaded basename, model-native description, or the exact official Bark
`v2/<language>_speaker_<0-9>` symbolic form. NUL, absolute/drive/UNC paths,
separators/traversal, file URIs, and environment-expansion forms fail closed.
The embedded server imports the same AR-owned 100,000-character and 500-chunk
ceilings, so environment overrides can no longer make dry-run and execution
disagree.

### VME and Omni/Comfy convergence retained

Linux VME's brightness/contrast, exposure, saturation, and hue-shift manual-BPM
targets and the complete `soft_pulse`, `kick_flash`, and `kick_punch_zoom`
presets remain production-bound through fixed compiler-owned FFmpeg grammar and
the existing revision/idempotency/inverse/event authority. No Windows VME code
or process was used.

The Omni/Comfy reusable API-graph catalog remains production-composed through
the existing authenticated `comfy.workflows` capability and singular product
CAS. Its exact lifecycle journal now covers creation, update, delete,
pre-commit retention, post-commit prior-reference release, interrupted removal,
replay, restoration of a proven active committed reference, and owner-conflict
failure. Recovery consults authoritative current/history truth and exact
reference identities; it performs no prefix scan or broad cleanup and never
removes the active document's reference.

### Combined evidence and current truth

- one combined CPU/static integration gate passed **285 tests in 62.29s**;
  the single native CPU FFmpeg-render case was deliberately deselected because
  this gate verifies adaptation seams rather than re-running donor execution;
- after mechanical formatting of two AR-owned files, the affected Comfy
  catalog/recovery plus self-awareness projection passed **20 tests** again;
- focused Ruff lint is clean; AR-owned touched files are format-clean, and the
  large embedded donor TTS server was linted without an unrelated whole-file
  restyle;
- generated product truth remains **48 capabilities, 48 OpenAPI paths, 57
  examples, and 107 schemas** on the one public ingress at port `10190`;
- self-awareness reports exact creative donor coverage over all **148**
  preserved source files in **15** disposition groups, with unresolved source
  still visible rather than silently counted as ported.

No UI, GPU/model load, model download, donor daemon, Comfy/TTS server, WSL
distro, network request, second Python, venv, or new listener was started. All
pytest processes exited through their captured command handles. The separate
`research_llama` llama-fork workload and its GPU/`vmmem` resources were not
started, stopped, signalled, or otherwise touched.

### Next bounded build frontier

The highest-value remaining foundation work is exact flattened optional
component/model/custom-node locks for TTS, each Omni family, ACE-Step/Audio
Lab, and Comfy against the one shared Python graph. Other explicit next slices
are TQ reviewed-publication composition, durable recursive approval
pause/resume, qualified skill/profile routing, private-worker/global-scheduler
queue projections, broader Comfy saved-run/asset behavior, and the remaining
VME beat/effect/audio sources. Weighted/GPU qualification waits until the GPU
owner changes. No further UI work may begin without first telling the user.

## Omni/Comfy exact static lock-evidence continuation

The next lock tranche stopped at the honest qualification boundary rather than
manufacturing runnable locks. A new strict inventory and schema bind every
locally provable Omni/Comfy input: retained Comfy core/Manager/ACE-Step pins,
the exact Omni bridge and source-transfer manifests, all twelve live
engine/variant families, ACE-Step and Audio Lab auxiliary registries, and the
one immutable MiniMax weight revision. Seven candidate units remain explicitly
`pending_non_installable`; zero component-pack locks were authored because none
has complete local file/license/SBOM/resolved-CPython evidence.

The inventory also compares the donor's non-lock constraints with the current
qualified foundation and records seven exact declaration conflicts. These are
clean-rootfs solver inputs only, not evidence for a venv or second Python. The
generic worker proves `omni.core` consumes FastAPI/Pydantic/Uvicorn service
roots; ACE-Step and Audio Lab inherit that dependency. Direct Comfy/Manager
service dependencies remain unknown because their requirement trees are not
preserved locally.

Seven focused tests and the 22-test bounded inventory/disposition/bridge/
source-transfer aggregate pass; Ruff is clean. The work performed no network,
download, installation, process, optional import, model/GPU operation, WSL,
port, environment, or UI action. Continue one candidate at a time by producing
its exact manifest, license, SBOM, and CPython 3.14.7 solve before using the
existing component-pack driver.
