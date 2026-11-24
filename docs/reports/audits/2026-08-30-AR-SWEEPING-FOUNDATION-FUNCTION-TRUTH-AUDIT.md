# Agent Rocko sweeping foundation-function truth audit

Post-audit repair update (2026-08-30): `logs.read` is now bound over the
sanitized durable operation log. `operations.control` is now bound only for
five explicitly registered owner-checked cancellation mappings, and
`resources.control` is bound only when H2 is present for exact fenced
non-forced lease release. The original findings below remain point-in-time
evidence; see `docs/foundation/narrow-normalized-control-plane.md` for the
implemented boundary.

Date: 2026-08-30

Scope: current non-UI Agent Rocko source, production composition, retained
portable Linux artifact, and TQ/TTS/Omni/ComfyUI/VME donor-transfer claims.

## Executive verdict

Agent Rocko has a large, robust, well-tested **foundation kernel**, but the
whole application foundation is **not complete**. Earlier blanket statements
that the foundation, TQ port, or all non-UI behavior was complete are
superseded by this audit.

The main failure was classification: contracts, catalogs, routing names,
transaction mechanisms, and focused tests were repeatedly counted as finished
product behavior even when the production handler, installer, backend,
runtime consumer, or Linux promotion was missing.

What is genuinely strong includes the one-ingress architecture, direct-Python
policy, typed application-service registry, durable state authorities,
mediated-tool authorization kernel, core CEO/sub-orchestrator graph, artifact
authority, much of the TTS/VME adapter layer, process containment, and clean
normal-case shutdown.

What is not complete includes full TQ tools/skills/profiles, Playwright product
browser control, three declared application capabilities, optional component
installation beyond Codex, most inference and creative component lifecycles,
current Linux packaging, truthful readiness/self-awareness, autonomous
schedules, production learning/skill publication, several H2 integrations,
comprehensive product-readable logging, and safe already-installed distro
replacement.

## Audit method and meaning

This was a code-first audit. Planning files and prior reports were used as
requirements and history, not accepted as proof. Evidence included:

- production `serve` and distro composition call sites;
- the 44-capability catalog versus concrete production bindings;
- effective mediated-tool composition rather than schema presence;
- TQ donor tools, profiles, maintained skills, and curated skills;
- optional-component locks, pack drivers, shared dependency graphs, and the
  actual promoted rootfs contents;
- resource, logging, persistence, cancellation, and shutdown call sites;
- a real default source boot and capability-discovery request;
- a clean whole-product Stop and post-stop listener/process check;
- the full ordinary repository test and lint gates.

Classification used here:

- **working**: concrete production composition and proportionate evidence;
- **partial**: useful concrete behavior exists, but the advertised family or
  required integration is incomplete;
- **scaffold-only**: contracts/catalogs/tests exist without production
  execution;
- **absent**: required product behavior is not implemented;
- **unverified**: implementation may exist, but current environment/release
  evidence does not prove it.

No model was downloaded or loaded, no GPU workload ran, no donor service was
started, and no foundation code was repaired during this audit.

## Live default-source truth

A fresh real `python -m agent_rocko.cli serve` run on loopback advertised all
44 application-service contracts. Runtime discovery reported:

- 26 available and request-ready;
- 6 degraded but request-accepting;
- 8 unavailable and non-request-accepting;
- 4 degraded and non-request-accepting.

The six limited/degraded request-accepting services were Comfy management and
workflows, media audio, media finish, self-build management, and VME render.
Several of those accepted only analysis, history, dry-run, or otherwise
blocked execution.

The twelve non-request-accepting services were:

- `harness.chat`
- `harness.operations`
- `logs.read`
- `models.inference`
- `models.manage`
- `omni.generate`
- `operations.control`
- `orchestrators.chat`
- `resources.control`
- `tts.manage`
- `tts.synthesize`
- `tts.transcribe`

That run intentionally represented the default source environment: model
harness, embedded TTS/Omni engines, and source H2 configuration were not
enabled. It is useful proof of the default shell, not a claim about every
optional configuration.

Whole-product Stop returned HTTP 200 with `clean: true`, two participant
results, zero registered survivors, and zero cgroup survivors. Port 10190
closed and no matching Python `serve` process remained.

## Application-service truth

The catalog declares 44 capabilities. Normal `serve` binds 37. Enabling and
successfully bootstrapping the optional model harness can bind four more.
Exactly three are never bound in production:

- `logs.read`
- `operations.control`
- `resources.control`

The registry correctly reports them unavailable, but OpenAPI and discovery
still advertise the routes. The contract surface is therefore broader than
the executable surface.

Important family findings:

| Foundation family | Status | Truth |
|---|---|---|
| Artifacts, contracts, discovery | Working/partial | Concrete read/content/catalog authorities; artifact management has qualified limits. |
| Settings | Partial | Durable revision-checked storage and API work, but runtime subsystems do not consume the values; activation remains environment-driven. |
| Canvas | Partial | Durable Canvas storage and API work, but Canvas is not integrated into capsule lifecycle or model chat context. |
| Product state, operations read | Working/partial | Concrete bounded projections; unified operation control is absent. |
| Observability/resources read | Partial | Useful content-free read plane; some collectors/dependencies are absent and resource control is unbound. |
| Components | Partial | Catalog, state, dependency planning, and first-run projection work; installation breadth is largely absent. |
| Harness/models | Partial/conditional | Real handlers and providers exist but are opt-in, default-unbound, and lifecycle management is narrow. |
| Orchestrators/history/implementation | Partial | Durable graph/read/manage/history are real; chat and autonomous execution depend on missing/disabled harness paths, and implementation truth can be optimistic. |
| Self-build | Partial | Gap/proposal/candidate/review mechanisms exist; behavioral qualification, production tool composition, promotion handoff consumption, and identity safety are incomplete. |
| TTS/Omni/Comfy/VME/media | Partial | Significant real adapters and local functions exist; install/runtime/resource and donor-parity work remains. |
| System health/shutdown | Partial | Normal shutdown works; readiness and retry semantics contain serious defects. |

### Readiness and self-awareness overclaim

`system.health` returns a top-level ready state even when model, TTS, Omni, or
creative execution is unavailable. Component and orchestrator management also
report ready when important execution paths are absent. The implementation
graph can treat those optimistic statuses as implementation proof. This means
AR's current self-model can truthfully list many records but can still
incorrectly conclude that a requested behavior is implemented.

Gap assessment checks the presence/status of requested capability records. It
does not discover missing donor tools, specialist skills, installer breadth,
or semantic parity by itself.

Implementation indexing is also a synchronous startup dependency. Before the
HTTP listener binds, normal `serve` refreshes the implementation graph by
walking, reading, hashing, and AST-parsing the bounded source tree. A timeout,
limit breach, unreadable file, or concurrent source change aborts startup
instead of serving the last verified index and reporting degraded awareness.
This turns a useful diagnostic/self-awareness facility into a whole-product
availability gate and repeats avoidable work for unchanged files.

## TQ tools, skills, roles, and profiles

Detailed evidence is in
`docs/reports/harness/2026-08-30-AR-TOOLS-SKILLS-PROFILES-PORT-AUDIT.md`.

The honest classification is **partial**:

- AR has four always-present repository read tools and dynamic projection of
  request-ready application services.
- Nine self-build/candidate/web/publication tools have implementations and
  tests but are not injected into ordinary production agents.
- Web, browser, computer, dedicated creator, and publication worker routes
  have role/skill/contract scaffolding without their production backends.
- TQ has 59 parsed profiles, 18 maintained `SKILL.md` procedures, and 33
  curated executable skills. AR has 11 hard-coded roles, 12 inline skills, and
  11 phase routes, with no built-in maintained/curated skill catalog.
- AR's skill-package authority is library/test-level and is not merged into
  production routing.

For empty-tool recursive phases, the operation path can fall back to raw model
execution. That permits a `browser-control`-named phase to run a model without
a browser backend instead of proving browser behavior. Routing metadata must
not be counted as executable capability.

### Playwright correction

Playwright/Camoufox is a real TQ product browser capability. AR currently uses
Playwright only from external UI qualification scripts. The broad CPython 3.14
constraints mention browser packages, but the lean rootfs, optional component
catalog, production tool registry, application services, and process lifecycle
do not provide browser control.

The product requirement is now explicit: Playwright/browser automation must
be an optional first-class AR-mediated tool. It must share the one Python and
one authority/resource/artifact/logging plane, own and kill its processes, and
add no public port. It is not yet implemented.

## Model harness, CEO fabric, learning, and self-building

The CEO/sub-orchestrator capsule graph, teams, visibility grants, durable
mailboxes, conversation events, history, exact tool approval, worker/reviewer
operation DAG, and implementation graph are concrete and production-composed.

The broader autonomous harness is **partial**:

- installed Linux startup does not enable the model harness or export provider
  routes by default;
- when enabled, bootstrap currently composes one worker and one reviewer route
  from environment configuration rather than a dynamic specialist fleet;
- Codex is the only product-qualified native CLI component; Grok remains an
  adapter/catalog intention without a qualified installer;
- schedules are dispatched only by an explicit API action; there is no
  background schedule clock and no autonomous mailbox consumer;
- sub-orchestrators do not recursively delegate full nested orchestrator
  operations; current operation execution is worker/reviewer shaped;
- benchmarked learning, learned artifacts, skill packages, and related H5
  mechanisms are not production-composed into routing;
- the production self-build qualifier runs only two static checks and does not
  run a general behavioral test plan;
- installed promotion is always reported false and promotion readiness emits a
  handoff without a production consumer;
- the generic application-tool payload cap is too small for arbitrary
  nontrivial self-edits, while dedicated self-build tools are not injected.

### Critical harness correctness defects

Independent worker/reviewer operation completion is not presently trustworthy:

- the reviewer skill asks for strict JSON, but recursive model requests do not
  require a JSON object;
- any reviewer model text is persisted, after which every acceptance check is
  unconditionally marked passed;
- every reviewer must depend on a worker, but every worker is not required to
  have reviewer coverage;
- existing tests accept plain `independent approval` text as completion proof.

Capsule authority/isolation is also incomplete:

- empty parent capability/project sets bypass child subset checks, allowing an
  empty-capability sub-orchestrator to mint a child with arbitrary entries;
- `orchestrators.manage` does not bind the caller identity to the selected
  parent/owner branch, so granting that capability to a sub-orchestrator gives
  broader graph-management reach than the capsule tree implies;
- `dedicated_process`, `sandbox`, and `remote_node` isolation values are stored
  as metadata but do not change execution containment.

Model-visible application tools also include inference and operation-management
services. A chat can hold one provider lease while a nested tool requests the
same provider capacity or starts synchronous nested work, producing avoidable
backpressure/resource traps. Recursive effectful work cannot pause for user
approval; approval-pending becomes failure rather than a durable resume point.

Goal acceptance IDs, teams, and schedules are durable records, but goal
transitions do not require acceptance evidence, teams do not allocate work,
and scheduled mailbox assignments have no background consumer.

### Independent review identity defect

Self-build proposals record a raw capsule ID such as `rocko`. Mediated
application-service calls identify that logical capsule as `capsule/rocko`.
The independent-review guard compares raw strings. The same logical capsule
can therefore appear distinct across namespaces and satisfy the current
reviewer inequality check. Identity must be canonicalized before self-build
qualification can be called independently reviewed.

## H2 resource governance and scheduling

The durable global broker, admissions, leases, fencing, quotas, and governed
execution primitives are real and extensively tested. Several important
production gaps remain:

- first-start resource configuration contains no provider slots, while model
  harness bootstrap requires a slot for each configured chat/worker/reviewer
  provider; enabling a provider can fail without manual custom configuration;
- the resource configuration is reused indefinitely, so hardware/provider
  changes are not automatically reprovisioned;
- TTS gateway/model workers are contained for shutdown but bypass the global
  broker; TTS H2 lifecycle modules have no production call site;
- in-process VME/media-audio work uses local locks rather than H2;
- preemption and adaptive concurrency controllers are library/test-level;
- `resources.control` is unbound;
- no autonomous schedule dispatcher is running.

This is a capable kernel with incomplete whole-product adoption.

## Optional components and unified dependencies

The one-Python rule is real for the retained Linux base: direct CPython 3.14.7,
no venv, no user site, and one public port. Shared dependency policy also
correctly requires immutable candidate-rootfs replacement rather than live
environment mutation.

The implementation breadth is **partial**:

- the optional catalog has 32 opt-in components and five shared dependency
  groups;
- only vLLM and Codex have catalog targets marked qualified;
- only Codex has a real product component lock and production installer;
- there are no general product component-pack locks;
- vLLM has a dependency proof but no product installer/private-worker
  lifecycle;
- Grok, all four llama.cpp variants, all TTS packs, Omni, and Comfy lack full
  product install drivers;
- media-core and accelerated-inference group locks are real build-time inputs;
  Comfy, system media, and native-build groups remain pending;
- there is no user/API transaction coordinator from component selection through
  exact acquisition, shared graph assembly, candidate rootfs, qualification,
  and guardian promotion/rollback;
- update reporting compares installed state to the local catalog; it does not
  query upstream release sources;
- model-hub GGUF/safetensors acquisition is not a production surface.

The retained lean rootfs contains none of Playwright, Torch, vLLM, NumPy,
FastAPI, SoundFile, Transformers, Diffusers, ComfyUI, or Codex. That is honest
leanness, but it also means optional install behavior must be completed before
those capabilities are usable by a recipient.

## Creative distro transfer truth

The creative foundations contain significant tested code, but are not complete
product ports:

- TTS is the strongest donor transfer: all 87 donor gateway routes and 19
  inference adapters remain, and typed job/voice/project/synthesis/
  transcription/artifact/cancel behavior is substantial. Its core/model
  install path is nevertheless pending, only SpeechT5 retains live engine
  proof, its H2 helper is not production-composed, and its gateway is disabled
  in the lean default.
- Omni management/discovery is useful, but production generation currently
  accepts only MiniMax Music 3; the other engine families are source-transferred
  or deferred rather than production-complete.
- Comfy has real private-instance and API-workflow control, but no Comfy
  checkout is shipped, no product component driver exists, all 13 donor
  `omni_bridge` custom-node files are absent, and the shared Comfy dependency
  graph is absent. Its H2 lease covers the process rather than each workflow.
- VME project/timeline/compiler behavior is real: 16 command types, 22
  transitions, 15 effects, and 12 keyframe properties are retained. VME render
  currently aliases generic finished-media handling, while the full tested
  project-to-FFmpeg compiler has no production call site.
- VME audio provides 36 AR-owned NumPy/SFX recipes; 15 FluidSynth recipes await
  shared asset/dependency qualification.
- advanced finished-media donor effects remain deliberately deferred.

These are honest partial capabilities, not empty stubs, but they do not justify
a complete creative-convergence claim.

## Logging and observability

The structured operation log is robust: bounded records, secret-safe fields,
correlation, tracebacks, fsync, and 32 MiB rotation with retained compressed
archives. Observability has a durable content-free SQLite plane and bounded
query contracts.

The requested whole-product tell-all facility remains **partial**:

- `logs.read` is declared but unbound;
- HTTP access logging is intentionally suppressed;
- ordinary Python logging is not captured centrally;
- TTS, MiniMax, and Comfy worker logs do not share one bounded rotation policy;
- observability has hard storage caps but no pruning lifecycle;
- secondary telemetry-sink failures can be swallowed;
- sensitive prompts/content are intentionally redacted or hashed, so the log
  should be described as comprehensive operational evidence, not a plaintext
  transcript of secrets or user content.

The harness event store has a separate high-severity retention/replay defect.
Streams append without compaction, snapshots, or event retention. The default
read bound is 10,000 events; append 10,001 succeeds, after which ordinary
unpaginated status, recovery, transcript, and replay call sites can reject the
stream as over-bound. Execution leases also leave one persistent lock file per
stream with no cleanup path. Long-lived chats/operations can therefore enter a
poisoned unreadable state while their storage continues growing.

## Persistence, cancellation, shutdown, and performance

Durable SQLite/atomic-file state is broad and generally fail-closed. Normal
whole-product shutdown, cgroup/process-group containment, TERM/KILL escalation,
and zero-survivor proof are strong.

Critical gaps:

1. An incomplete shutdown receipt is persisted, and retrying the same exact
   shutdown ID immediately raises without rerunning participants or survivor
   cleanup. A transient failure can permanently poison exact retry.
2. A private-worker shutdown participant can return enough per-worker receipts
   to exceed the 64 KiB participant-result cap after the workers have already
   stopped, causing the coordinated shutdown to be recorded failed.
3. Cancellation is cooperative; a handler that ignores it cannot be preempted.
4. No global recovery loop resumes all unfinished creator jobs after restart.

Authorization has one cross-domain scope collapse: `product-state:read` can
request supplemental summaries for orchestrators, optional components,
private workers, global resources, VME projects, self-build, observability,
and model routes without enforcing those providers' narrower declared scopes.
That scope must either be explicitly treated as an omnibus administrative
privilege or each provider must enforce its own scope.

Performance/resource concerns:

- many authorities deliberately use SQLite DELETE journaling, FULL sync, and
  `BEGIN IMMEDIATE`; this is durable but serializes write-heavy concurrency;
- the HTTP listener permits concurrency but sends `Connection: close`, adding
  polling/remote connection churn;
- direct TLS handshake occurs synchronously before handler-slot admission, so
  a slow handshake can block the accept loop;
- host counters depend on optional `psutil`, and default resource observation
  has no VRAM collector.

## Portable Linux and installed-product truth

The visible retained rootfs is a real, previously qualified artifact:

- 1,249,505,280 bytes;
- SHA-256
  `90452810A9BF70308518F605F91445D90986F46AD7783973EEEE44D2E7092772`;
- direct CPython 3.14.7;
- no venv;
- clean fresh start/restart/stop evidence on port 10190.

It is not the current product. The retained generation differs from the
current source by 87 files: 39 added and 48 changed. It predates the current UI,
settings, Canvas, expanded application services, and related contracts. The
current 44-capability source has not been rebuilt, promoted, and requalified as
the portable Linux artifact.

### Installed distro build-identity defect

The Linbox snapshot invalidation key uses only `deps|setup|repo`. AR leaves
`deps` and `repo` blank and keeps a constant setup command. An already
registered WSL distro is not re-imported merely because a new rootfs is
present. The guardian can inject the new envelope build ID while old installed
code runs inside the reused distro. The next fresh launch is unaffected because
no `linbox-Agent_Rocko` distro is currently registered, but update/replacement
is not release-safe until installed source/rootfs identity is bound and
verified.

The portable builder also depends on hard-coded external Linbox host/base
inputs, unpinned apt resolution, and version-only pip constraints. The runtime
artifact is self-contained within its stated host requirements; an independent
reproducible build from this repository alone is not yet proven.

Packaged startup is loopback-only and does not expose TLS certificate/key or
trusted-proxy arguments. The source remote API is authenticated and TLS/proxy
qualified, but the shipped launcher does not make supported non-loopback use
available without replacement/custom launch plumbing. MCP/ACP server classes
also exist without production `serve` composition; the active remote seam is
the application-service HTTP API.

Static production-import tracing also found a material legacy cluster outside
the `agent_rocko.cli` composition. It contains skill/learning authorities,
the headless harness/MCP seam, old shared-ingress and TTS job/bridge paths,
remote-node authority, mediated web/publication/external operations, and
resource-preemption code. Focused tests still exercise parts of this cluster,
so green results can certify code the product never calls. These modules are
not empty `pass`/`NotImplementedError` stubs and must not be blindly removed;
each needs an explicit production-wiring, replacement, or archival decision.

One narrower contract mismatch was also confirmed: `comfy.manage` advertises
instance, model, custom-node, readiness, cleanup, job, event, cancellation,
idempotency, and dry-run behavior, while its synchronous production handler
implements only instance discovery/start/stop/status operations and exposes
dry-run only for start. The contract must be narrowed or those behaviors
composed.

## Verification result and its limit

The current ordinary repository gate completed:

- 2,166 tests passed;
- 10 tests skipped;
- 399 subtests passed;
- elapsed time 553.81 seconds;
- Ruff over `src`, `tests`, and `agent_rocko` passed;
- `git diff --check` found no whitespace errors (only existing line-ending
  conversion warnings).

Those results are meaningful evidence of code consistency. They are not a
completion score. The suite explicitly tests fail-closed unavailability,
catalog-only plans, dirty shutdown replay, and non-mount-ready donor surfaces.

## Repair priorities established by the audit

No repairs were made in this audit. The rational order is:

### P0: truth, identity, and lifecycle

1. Enforce reviewer JSON/evidence, require review coverage for every worker,
   and derive acceptance outcomes from verified evidence rather than marking
   them passed.
2. Close capsule child-capability and cross-branch management escalation;
   either implement or stop advertising process/sandbox/remote isolation.
3. Canonicalize self-build proposer/evaluator/reviewer identities and add a
   real independent-review authority boundary.
4. Make incomplete shutdown retry capable of re-running exact cleanup while
   retaining immutable attempt history; bound/aggregate large participant
   results.
5. Bind installed WSL source/rootfs identity to the guardian build ID and
   implement qualified replacement of an already-registered distro.
6. Make system, component, orchestrator, and implementation status describe
   executable truth, not catalog presence.
7. Resolve H2 provider-slot activation/reconfiguration before optional model
   harness enablement.
8. Fix harness stream replay beyond 10,000 events with pagination/snapshots,
   bounded retention/compaction, and stale execution-lock cleanup.
9. Remove synchronous full-source implementation refresh from the startup
   availability path; serve a last-verified index and refresh incrementally.
10. Enforce provider-specific supplemental product-state scopes or formally
    classify `product-state:read` as an omnibus administrative permission.

### P1: missing foundation behavior

1. Bind or explicitly remove `logs.read`, `operations.control`, and
   `resources.control`.
2. Add optional Playwright/Camoufox browser product tooling, then adapt retained
   TQ browser/web roles and skills.
3. Create the full tool/skill/profile behavior-transfer ledger and
   production-compose retained packages.
4. Implement immutable component/image transactions and truthful installers
   for inference, CLIs, TTS, Omni, Comfy, and shared dependency groups.
5. Connect Settings to runtime consumers and Canvas to capsule/chat context.
6. Put TTS and every heavy creative path under H2; activate bounded preemption,
   adaptive concurrency, schedule dispatch, and restart recovery.
7. Complete product-readable logging and bounded engine-log/observability
   retention.
8. Add packaged TLS/proxy launch support and current-source Linux promotion.
9. Classify each production-orphaned legacy module as wire, replace, or
   archive, and stop treating tests of unreachable paths as product proof.
10. Align `comfy.manage` metadata with its actual production behavior or
    implement the missing model/node/job semantics.

### P2: parity and performance

1. Complete VME project-to-render materialization, general Omni engines,
   Comfy/model/custom-node lifecycle, TTS packs, model hub, and advanced media
   effects.
2. Add upstream update discovery and optional connector packs.
3. Improve SQLite concurrency where measurements justify it, HTTP keep-alive,
   and nonblocking/bounded TLS admission.
4. Rebuild, relocate, install-update, GPU/mixed-workload, soak, and perceptual
   qualification only after the behavior is actually composed.

## Superseding statement

From this checkpoint forward, “foundation complete” must mean a capability is
production-composed, request-ready for its declared mode, dependency/install
ready, resource/lifecycle owned, remotely reachable where promised, reflected
truthfully in AR's self-model, and present in the current qualified portable
artifact. A schema, catalog record, role name, test fixture, or isolated library
does not satisfy that definition by itself.

## Post-audit repair addendum: event durability

Repair priority P0.8 is now closed for the originally demonstrated failure.
Complete replay no longer becomes unreadable at event 10,001: the store reads
the lifetime chain through bounded SQLite fetches, and the new page API exposes
continuity-verified incremental traversal. Explicit caller bounds still reject
an over-bound stream rather than silently returning a prefix.

The store now also supports explicit whole-stream retention for old terminal
streams and bounded stale execution-lock cleanup. Both operations acquire or
prove the exact OS-backed stream lease, and retention revalidates terminal age
and type inside the write transaction. Generic storage does not manufacture
unsafe partial snapshots or truncate hash chains.

Focused evidence is 22 passed with one expected platform symlink skip, plus a
clean Ruff result. Remaining performance work is narrower: migrate domain
projections that do not need lifetime materialization from `read_stream` to the
paged/sparse APIs, and add domain-owned snapshots only where measured replay
cost justifies them.

## Post-audit repair addendum: supplemental authorization and installed WSL identity

Repair priority P0.10 is closed in current source. `product-state:read` remains
the core aggregate capability scope but no longer grants every supplemental
domain. Untargeted reads select only providers whose declared domain scope is
held, explicit aggregate and narrow provider reads enforce that scope, and
core state remains usable with no authorized supplemental providers.

Repair priority P0.5 is also closed at the current-source implementation level.
Portable bootstrap grants the std-only native guardian explicit authority over
only `linbox-Agent_Rocko`. A stale registered generation is not unregistered
until a full distro recovery export and a separate AR persistent-state archive
are both fsynced. The guardian imports the verified active rootfs, restores
persistent state, and reimports the prior full distro on candidate failure. A
failed recovery retains the backup and fails closed. Linux setup remains the
only authority that derives installed identity from the envelope manifest.

Read
`docs/reports/audits/2026-08-30-AR-AUTHORIZATION-AND-INSTALLED-DISTRO-P0-CLOSURE-REPORT.md`
for implementation and evidence. This addendum does not claim a live
unregister/reimport test or a current portable-rootfs promotion; those remain
deliberate release gates.

## Post-audit repair addendum: generic Omni application seam

The P2 phrase "general Omni engines" is now narrower. Current production
source composes the generic worker manager into `omni.generate`, with closed
schemas for all 29 supported transferred modes, exact worker/operation/
idempotency identity, artifact-only media input, bounded private adaptation,
CAS output import/lineage, replay safety, and durable exact cancellation.
Moshi and Audio Lab `generate_ranked` remain explicit unsupported cases rather
than stubs or false success.

What remains is optional dependency/model-pack installation and representative
weighted engine/variant qualification, not the generic public application or
artifact boundary. Default source discovery may still report `omni.generate`
non-request-accepting when no MiniMax or generic worker is loaded; that is
correct runtime truth. Read
`docs/reports/creative/2026-08-30-AR-GENERIC-OMNI-APPLICATION-BOUNDARY-CLOSURE-REPORT.md` for the
implementation, bounds, 101-test focused evidence, and remaining gate.

## Post-audit repair addendum: operation planning and fleet discovery

The original audit's missing preset and allocation-preview findings are now
partially superseded by
`docs/reports/harness/2026-08-30-AR-TQ-PLANNING-AND-FLEET-DISCOVERY-CLOSURE-REPORT.md`.

Current source has a state-neutral exact allocation preview and a strict
versioned inference-engine preset authority. Both use the existing singular
application-service, optional-component, routing, and H2 owners. The public
catalog is 47 capabilities/paths with 42 examples. The generated OpenAPI also
now correctly exposes the existing conversation-overview action and its
repeated bounded operation-ID query.

This does not close runtime fleet lifecycle. Preset loading, exact caller-model
adoption, private-worker generation, route/lease rollback, aggregate readiness,
and multi-role inference-team lifecycle remain explicit gaps. No UI, model or
GPU execution, dependency install, second Python, venv, donor daemon, or new
listener was added.
