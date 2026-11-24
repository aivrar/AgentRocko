# Pre-UI whole-product convergence requirements

## Purpose

This document is the requirements crosswalk for the backend work that must make
Agent Rocko ready for one coherent GUI. It prevents the pre-UI implementation
from shrinking into only an HTTP gateway or a collection of donor route
proxies. It is a delivery map, not a new lifecycle authority or persistent
goal.

The user authorized these areas to be implemented consecutively on 2026-08-28.
Visual UI implementation is still excluded: the user must be told before it
starts, and the GUI options must be explored with the user first.

## Authority and source treatment

The controlling order is the current user request,
`CURRENT-USER-DIRECTIVES.md`, current source and maintained tests, `README.md`
and accepted ADRs, the mentor build plan, `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`, and
then donor inventories and appendices. Dated audits are evidence, not current
runtime truth.

This crosswalk incorporates the complete design-concept families, including
the easy-to-lose requirements in sections 12-32: API-first capability
contracts, hybrid direct/private-service execution, performance doctrine,
role-separated orchestration, capsule privacy, the global execution pool,
elastic capacity, migration evidence, isolated Operations Center donors,
generation-aware clients, adaptive hardware/model/endpoint representation,
one public ingress, the competitive watchlist and assimilation loop, Omni
operational evidence, the shared model-engine substrate, unified media and VME
project semantics, creator-chat ownership, compaction, historical recall, and
archive-backed learned skills.

The historical donor recommendation to retain four permanent Python/Torch
environments is superseded. Agent Rocko is one Linux distro with one direct
AR-owned CPython by default. Compatible dependencies, immutable model blobs,
wheel/source caches, and qualified native libraries are shared. A narrow,
immutable compatibility environment is allowed only after a real conflict is
reproduced, documented, and bounded.

## Product-wide invariants

Every area below must preserve these rules:

1. Agent Rocko is one installed Linux product, not four distributions stacked
   together. Donor identities remain provenance during migration.
2. One stable AR ingress is the public front door. Private workers may use Unix
   sockets or managed loopback listeners, but clients do not manage donor
   ports.
3. Every major capability remains available to authorized independent clients;
   using the AR harness is optional. Internal AR callers use faster typed
   application services, while public adapters reach the same services and
   authorities.
4. State transitions have one owner. APIs, compatibility projections, future
   UI surfaces, collectors, and clients must not become competing lifecycle,
   resource, persistence, or completion authorities.
5. Stable service, build, instance, capsule, session, operation, workload, job,
   model, placement, endpoint, project revision, artifact, event, receipt,
   lease, and incident identities remain distinct where applicable.
6. Model definition, loaded placement, endpoint, replica/sequence capacity,
   and routing pool are separate objects. Installation, process liveness,
   readiness, model residency, operation acceptance, running, persistence,
   technical verification, quality review, draining, unload, stop, and cleanup
   are separate observable states.
7. `verified`, `qualified_with_limits`, `blocked`, and `deferred` are explicit
   evidence grades. A catalog entry, downloaded model, live process, ready
   port, accepted request, job ID, or structurally valid file does not by itself
   prove a usable capability.
8. Missing, stale, partial, estimated, private, inherited, imported, unknown,
   and not-applicable data are distinct. Unknown tokens, cost, capacity, or
   health must never silently become zero or healthy.
9. Deadlines, cancellation, backpressure, admission, resource leases,
   idempotency, optimistic revisions, crash ambiguity, final receipts, cleanup,
   and restart recovery remain end-to-end contracts.
10. Large media and model bytes use immutable artifact/content identities,
    manifests, ranged transfer, or authorized data-plane paths. The control
    gateway must not copy or re-encode them unnecessarily.
11. Raw prompts, completions, memories, tool arguments/results, credentials,
    artifact contents, and private capsule history stay with their owner unless
    a separately authorized evidence view is requested.
12. CPU, RAM, GPU, processes, handles, I/O, network, provider quotas, cost,
    power, and thermal pressure are bounded. Interactive, control-plane,
    cancellation, monitoring, and recovery capacity is protected.
13. No fancy precarious voodoo code: no generic shell escape, runtime code
    injection, task-string guessing, reflection wiring, monkeypatch-dependent
    production behavior, implicit global state, retry mazes, or hidden fallback
    success.
14. Speed is King; Quality is God: measure stage latency and p50/p95/p99,
    first-token/first-progress/first-audio time, cold and warm behavior,
    throughput, queueing, cache effects, memory growth, cleanup, and result
    quality without weakening authority or evidence.
15. Visual UI work remains out of scope until the user is notified. All future
    views consume the contracts produced here and remain projections.

## Area 1: typed application services and capability catalog

### Deliverables

- One explicit, versioned registry of application-service definitions for the
  harness, model inference and management, TTS, Omni, ComfyUI, VME, artifacts,
  operations, components, resources, logs, settings, and shutdown.
- One invocation contract used by trusted in-process calls and transport
  adapters. It enforces the same caller identity, scope, data classification,
  request/response bounds, deadline, cancellation, audit attribution, and
  normalized outcome before dispatching to existing authorities.
- Static contract truth is separate from dynamic runtime truth. Definitions
  describe schemas, routes, operations, execution boundaries, required grants,
  and limits; listener/resource/component/worker authorities report whether an
  exact build/instance is installed, ready, loaded, busy, degraded, blocked, or
  absent.
- Discovery exposes capability and contract identity without leaking private
  listener addresses, secret material, or unauthorized capsule/project state.
- Donor compatibility routes map to the same service definitions. They do not
  create separate implementations or flatten away engine-specific fields.

### Acceptance

- Direct, CLI/protocol, and future HTTP callers execute one handler/service path
  and receive the same semantic result and error family.
- Missing scope, unavailable/blocked state, expired deadline, cancellation,
  malformed JSON, excessive input/output, route collision, and unknown
  capability fail closed before effects.
- The catalog represents absent optional capabilities honestly and can remain
  useful with no TTS, Omni, ComfyUI, local model, GPU, or training pack.
- Existing listener discovery, optional-component state, H1 routing, H2
  resources, H3 operations, artifacts, and logging remain authoritative rather
  than being copied into mutable registry booleans.

## Area 2: authenticated, versioned remote ingress

Implementation checkpoint: the native `/api/v1` transport, durable scoped
credential authority, one-time token issuance/list/revocation CLI, direct TLS
and authenticated trusted-proxy modes, request replay fencing, request/byte/
concurrency quotas, bounds, core health/shutdown bindings, and ordered SSE are
implemented on the existing listener. HTTPS + SSE is the stable base streaming
choice; AR will not hand-code a precarious WebSocket stack. Compatibility
translators are intentionally coupled to their real service transfers so route
names cannot overclaim semantics. See
`docs/foundation/remote-ingress-operations.md`.

### Deliverables

- One configurable AR HTTPS/WebSocket address per host or installation, with
  loopback-safe defaults and explicit non-loopback bind policy.
- TLS or a deliberately documented trusted reverse-proxy boundary; scoped and
  revocable client/node identities; capability permissions; rate and quota
  limits; body, stream, connection, and deadline bounds; audit attribution; and
  safe discovery.
- Native versioned AR APIs plus truthful compatibility namespaces, including
  OpenAI-compatible inference where semantics fit and donor-compatible routes
  where real clients require them.
- Streaming for chat, events, progress, audio, and other incremental results
  with end-to-end backpressure and cancellation.
- Short-lived authorized direct data-plane access only when measured large-file
  performance requires it. Discovery, authority, audit, and job control still
  begin at AR ingress.

### Acceptance

- An independent client can discover and invoke authorized capabilities without
  using Rocko chat or the GUI and without learning any private worker port.
- Anonymous, revoked, out-of-scope, over-quota, oversized, stale, replayed, and
  wrong-version requests fail deterministically and are auditable.
- A stalled backend cannot exhaust ingress; internal replacement can warm and
  atomically receive new traffic while durable operations remain reconnectable.
- Public compatibility cannot hide important Omni placement, TTS controls,
  VME revision semantics, model identity, or capsule authority.

## Area 3: normalized operations, jobs, events, artifacts, and errors

Implementation checkpoint: normalized lifecycle/job/error contracts, the
read-only H3 projection directory, generation-aware cursor/event replacement,
the large-media content-addressed artifact/lineage/reference authority, and
separate durable/transient CAS job-document stores are implemented. Existing
specialized authorities remain the transition owners. Raw remote artifact-byte
delivery and donor-specific operation projection adapters are deliberately
coupled to Areas 4-5 so absent runtimes and routes are not advertised. See ADR
0030 and `docs/foundation/product-state-media-and-documents.md`.

### Deliverables

- One operation vocabulary across immediate, streaming, and asynchronous work:
  validate/dry-run, submit, admit, start, progress, persist, technically verify,
  quality-review where required, complete, cancel, fail, recover, drain, unload,
  and clean up.
- Stable AR operation/job identities plus exact donor-native IDs as provenance;
  exact owner, execution mode, idempotency key, expected revision, timeout and
  cancellation semantics, resource evidence, outputs, final receipt, failure
  classification, and cleanup state.
- Durable snapshots and append-only events with generation and monotonic cursor,
  bounded replay, replacement snapshots, explicit stale-state removal, and
  authoritative catch-up after disconnect.
- Immutable content-addressed artifacts, byte-range delivery, manifests,
  integrity, provenance, lineage, related artifacts, retention, and reference-
  aware deletion.
- A versioned job-document service for mutable project/workflow state with
  atomic snapshots, append-only change history, CAS/expected-revision commands,
  schema migration, backups, last-known-good recovery, and durable versus
  transient field separation.

### Acceptance

- Client timeout becomes `unknown`/indeterminate until exact state is inspected;
  it never automatically duplicates inference, synthesis, download, or media
  work.
- Disconnect/reconnect, process restart, and UI closure do not silently kill an
  authorized durable job or treat a stream as the system of record.
- Concurrent edits conflict or rebase explicitly and never overwrite a newer
  project/timeline revision silently.
- Every modifying command has target, scope, current state, proposed diff,
  authority, risk, idempotency, deadline, cancellation, receipt, recovery or
  rollback, and audit linkage.

## Area 4: private worker lifecycle and complete shutdown

Implementation checkpoint: the durable private-worker registry now composes
the existing listener state machine, exact distro containment, TTS and MiniMax
supervisors, and H2 cleanup without replacing their singular authorities. TTS
and MiniMax reserve before spawn, commit after readiness, heartbeat, reconcile
restart identity, and release with exact cleanup. MiniMax additionally admits,
binds, renews, and releases CPU/RAM/VRAM/process/I/O ownership. The distro
coordinator always runs private-worker cleanup and, when H2 is enabled, refuses
unconfirmed activities and proves zero resource ownership before its durable
shutdown receipt is clean. See ADR 0031 and
`docs/foundation/private-worker-lifecycle-and-shutdown.md`.

### Deliverables

- One supervisor/listener registry owns private listener allocation, process
  identity, readiness, leases/heartbeats, generation, draining, restart,
  adoption, quarantine, and release.
- In-process execution is preferred where dependencies and crash boundaries
  allow it. ComfyUI, model servers, incompatible engines, and crash-sensitive
  GPU workers use private Unix sockets or managed loopback only when needed.
- Every adapter declares launch, readiness, load, unload, cancel, stop, hard
  release, warm/idle policy, supported placement, expected outputs, probes,
  blockers, and cleanup verification without claiming unsupported behavior.
- Heavy workloads live in identifiable resource groups/cgroups. The same
  authority serializes admission against cleanup, protects the control plane,
  and distinguishes process memory, live engine cache, GPU allocations,
  file-backed cache, swap pressure, and durable data.
- User shutdown, guardian shutdown, failure cleanup, and update handoff stop the
  exact distro process tree, internal listeners, workers, model placements, and
  resource/activity bindings with a durable receipt.

### Acceptance

- Port reservation precedes spawn; readiness commits it; stale registrations
  expire; restart reconciles actual process/listener identity.
- Cancellation and shutdown reach the exact child process group and produce
  zero survivors, listeners, leases, activities, or unowned cleanup records.
- Closing a client view does not cancel work; explicit job or whole-product
  shutdown does.
- No global cache dropping or model-wide sibling cancellation is used as a
  cleanup shortcut.

## Area 5: headless creator capability transfers

### Delivery order

1. ComfyUI workflow submission, validation, queue/history, progress, artifact,
   capability/model discovery, cancellation, and private lifecycle through AR.
2. Broader Omni dedicated workers, Audio Lab/ACE-Step and qualified standalone
   sharded execution, retaining single-device, component placement, staged
   execution, sharding, replicas, and explicit CPU offload as distinct plans.
3. Remaining TTS engine families, preserving voices/consent, language,
   pronunciation/SSML, cloning/reference, streaming, long-text chunks and
   partial reruns, ASR/timing/captions, and audio-quality evidence.
4. VME media ownership/library, project/timeline commands, FFmpeg render and
   finishing, preview, export, optimistic concurrency, and live revision
   events. The separate VME Windows build stays excluded.

### Current Area 5 checkpoint: ComfyUI control plane transferred

ADR 0032 implements delivery item 1 at the control-plane and private-worker
layer. The one application-service registry now supplies typed Comfy analysis,
live node/model/system discovery, durable submit/status/events/cancel, bounded
output import into the common artifact store, dry-run-first instance management,
direct shared-Python private launch, H1/H2 ownership, exact shutdown and restart
adoption. The donor gateway, generic proxy, public ports, venv and output paths
were not copied.

This is `qualified_with_limits`, not full Area 5 acceptance. CPU/local fixtures
proved contracts, ambiguity handling, exact child cleanup and synthetic H2
ownership without loading a model or touching the occupied GPUs. A real
installed Comfy workflow with remotely retrieved bytes, applicable perceptual
review and portable Linux cleanup remains required. Broader Omni placement,
Audio Lab/ACE-Step, remaining TTS families, VME/media transfer and the shared
CPU finishing service remain later delivery items. Read
`docs/foundation/headless-comfyui-workflows.md` before extending the slice.

### Current Area 5 checkpoint: Omni catalog/placement and native media

ADR 0033 adds a strict twelve-family Omni engine/variant catalog and binds
trusted, weight-free placement analysis to `omni.manage`. Dedicated
single-device work, compatible standalone sharding, component split, staged
execution, independent replicas, and explicit CPU offload remain distinct.
Catalog discovery does not observe GPUs; analyze re-observes authoritative
hardware and distinguishes valid placement from actual adapter/component
execution readiness. Broader engine adapters remain deferred rather than
being inferred from catalog rows.

ADR 0034 adds the shared CPU-first `media.finish` service. It accepts immutable
artifact identities and typed transforms only, durably reserves before
execution, runs FFprobe/FFmpeg without a shell under H2 and exact containment,
supports cancellation and explicit restart recovery, validates output, and
publishes both media and a readable processing-manifest artifact. Real
CPU-only WAV and MP4 fixtures pass without loading a model or GPU.
`vme.render` originally used that compatibility runtime; the 2026-08-30 VME
transfer now gives it a dedicated persisted-project/compiler authority while
reusing the same H2/native/CAS substrate. Multi-segment generic finishing,
two-pass mastering, stabilization, perceptual review, and portable Linux
qualification remain explicit later gates.

### Current Area 5 checkpoint: typed TTS application services

ADR 0035 binds `tts.manage`, `tts.synthesize`, and `tts.transcribe` to the
existing private TTS gateway without publishing its listener or copying a
generic proxy. Engine-specific request fields, voice consent, long-text durable
submission, owned status/events/cancel, replay-fenced chunk edit/rerun,
verification, captions/timing, immutable output import, and artifact-based
transcription now use the common application, operation, artifact, ingress,
logging, and shutdown authorities. The gateway schema remains engine truth;
the optional-component authority remains installation/update truth.

The complete TTS-named regression family passes without loading a model or
using a GPU. Individual optional engine packs, live perceptual review, remote
raw artifact ranges, and portable Linux installation remain separate gates.
Read `docs/foundation/headless-tts-application-services.md` before extending
the slice.

### Current Area 5 checkpoint: typed VME project and timeline authority

ADR 0036 upgrades the first VME persistence slice from envelope-only JSON to
an AR-owned media/project/timeline authority. `vme.projects` and `vme.timeline`
are now bound to the authenticated application-service ingress. The separate
Windows build and donor 159-route bridge remain excluded.

Projects use one immutable artifact identity through a bounded `media_bin`;
non-text clips refer to stable media IDs, and public filesystem source fields
are rejected. Preview is non-mutating. Apply requires an exact revision or
change token, durable command/idempotency identity, and produces ordered
generation/cursor events, affected entity IDs, and an inverse description.
Project references protect media from premature artifact deletion.

Core track/clip/media/transition semantics and the bounded persisted-project to
FFmpeg production call path are qualified locally. `vme.render` has its own
durable operation semantics but shares the CPU-first finishing runtime's
contained H2/native-process and CAS substrate. Advanced donor
effects/animation/composition parity, real perceptual output, artifact-range
delivery, and portable Linux proof remain separate gates. No new Python, venv,
public port, GPU/model load, or UI was added.

### Shared substrate

The creator engines share capability/model registries, transactional asset
acquisition, compatible model blobs and caches, dependency receipts, H2
resources, worker supervision, durable operations, artifacts/media, logs,
observability, and ingress. They do not share one universal loader, inference
schema, mutable environment, or process. TTS and Omni-specific controls remain
truthful typed adapter fields.

The shared CPU-first finished-media service supplies bounded audio/video trim,
gain, normalization, limiting, format/channel/sample conversion, extraction,
audio replacement, remux, conventional scaling/frame-rate work, manifests,
progress, cancellation, and recovery even when no GPU or ComfyUI is available.
Learned restoration/enhancement remains optional and independently qualified.

### Acceptance

- Every advertised creator capability has a headless API path, retrieved real
  output, technical validation, applicable perceptual review, and cleanup
  evidence before UI support is claimed.
- Analyze/preflight does not load weights; current GPU and host pressure are
  rechecked immediately before execution; stable physical device identity is
  resolved inside each process after boot.
- Each cross-capability stage consumes immutable artifacts, produces its own
  provenance/receipt, and resumes from the last verified boundary.
- Native and learned finishing are labeled honestly; generative alteration is
  never described as lossless cleanup.

## Area 6: authoritative dashboard and observability data plane

Implementation checkpoint: ADR 0037 implements the single content-free event
and collector-health authority, bounded durable history, generation/cursor
replay, correlation indexes, delta/cumulative/gauge/distribution semantics,
known/estimated/included/local-hardware/unknown value states, p50/p95/p99
summaries, application-service audit feed, optional harness model-meter feed,
safe debug-log projection, live host counters, H2 resource projection, and the
authenticated `observability.read`/`resources.read` bindings. The six isolated
dashboard builds remain design donors only. Context/memory, training,
governance/incident/update, and evaluation/regression feeds without real
authority adapters report `unavailable`; fixture data is never promoted to
live truth. See
`docs/foundation/content-free-observability-and-resources.md`.

### Deliverables

- One authenticated, content-free-by-default, read-only observability gateway
  and adapter/collector-health registry before any dashboard control is added.
- Stable request, trace, operation, session, capsule, worker, route, model,
  placement, endpoint, job, artifact, incident, evaluation, training, component,
  and update correlations.
- Durable history with time/source watermarks, freshness, completeness,
  provenance, confidence, redaction declaration, collector health, and bounded
  queries/retention/backpressure. Streams are live hints, not durable history.
- Correct cumulative CLI token semantics; known, estimated, included, local,
  and unknown cost; H2 admission/capacity; queue and SLO measures; routing and
  fallback receipts; context/memory pressure; incident/provider health;
  evaluation/regression state; governance, approvals, drift, retention, and
  audit evidence.
- The six `isolated_side_work` products donate their schemas, reducers,
  fixtures, information architecture, tests, and useful components to one later
  Operations Center. Fixture-backed screens are never misreported as live
  backends or controls.

### Acceptance

- Observation access never grants control. A view, filter, search, reconnect,
  or collector cannot mutate production state.
- Missing, stale, disconnected, partial, and estimated data remain visibly and
  structurally distinct from healthy zero values.
- A request can be traced through orchestration, routing, execution, review,
  artifacts, and final delivery without exposing private content by default.
- Telemetry has explicit CPU/RAM/storage/database/network budgets and cannot
  steal protected interactive or recovery capacity.

## Area 7: optional dependencies, install, update, repair, and removal

Implementation checkpoint: ADR 0038 binds the strict optional catalog and
durable state authority to real `components.read` and `components.manage`
application services. Lean first-run disclosure, no-effect dependency planning,
expensive-work confirmation, update visibility, transactional rollback/restart
recovery, and the exact-hash native Codex lifecycle are source-qualified.
Pending catalog entries remain blocked. Production Python/source-build/model/
content drivers, resumable acquisition, complete SBOM/license handling,
reference-aware shared-blob removal, repair/disable execution, and portable
rootfs evidence remain per-pack gates; see
`docs/foundation/lean-optional-components.md`.

### Deliverables

- Keep the base distro lean and every heavy engine, CLI, model, trainer, and
  enhancement family opt-in. First run shows what is available, its purpose,
  exact or honest unknown size/time/cost, dependencies, hardware/licensing
  limits, and whether confirmation is required.
- Exact immutable dependency/source/model locks, hashes, license/provenance,
  SBOM, compatibility ranges, staged download/build, resume/cancellation,
  integrity and shard checks, atomic publication, verification, rollback,
  repair, update visibility, disablement, and scope-aware removal.
- Share qualified wheel/source caches, native libraries, model blobs, and direct
  Python packages where exact compatibility matches. Pack-specific manifests or
  guarded views may expose different layouts without copying content.
- A compatibility environment is a named optional pack with reason, owning
  engines, exact Python/dependency lock, resource/storage budget, independent
  lifecycle, and removal path. It is not an invisible fallback or donor venv.
- Installed capabilities remain dormant until used unless the user explicitly
  enables warm/startup policy, so installing everything does not serialize
  startup, reserve GPUs, spawn every worker, or slow unrelated paths.

### Acceptance

- Unselected optional components download and start nothing. Unqualified or
  incompatible targets remain visible but blocked.
- Interrupted install/update/remove recovers deterministically; prior qualified
  versions survive until the new version passes; shared blobs cannot be deleted
  while referenced.
- Update discovery identifies outdated engines and CLIs without automatically
  performing expensive work or changing credentials.
- One AR Python remains the default after every qualified compatible install;
  any exception has reproduced-conflict evidence and its own removal test.

## Area 8: OpenAPI, schemas, and independent reference client

Implementation checkpoint: ADR 0039 generates deterministic OpenAPI and a
hashed schema manifest from the application-service catalog used by direct and
remote invocation. `contracts.read` serves those documents on the existing
authenticated ingress. A standard-library client/CLI covers discovery,
invocation, SSE/terminal receipts, generation/cursor operation replay, native
cancellation, final snapshots, and resumable verified artifact ranges. The
bounded examples cover every required category and explicitly mark harness/
model routes that still require a qualified binding. The current artifact
projection is JSON/base64 and therefore not the final speed-optimized binary
transport; see `docs/foundation/native-api-and-reference-client.md`.

### Deliverables

- Generate a versioned OpenAPI/schema package from the same service contracts
  used by application services and ingress; do not maintain an unrelated
  handwritten API description.
- Provide bounded examples for discovery, authentication, chat/inference,
  operations/jobs/events, TTS, Omni/Comfy, VME, artifacts/ranges, components,
  resources/observability, cancellation, and shutdown.
- Provide a small dependency-light reference client and CLI that can discover
  capability/schema versions, invoke immediate and durable work, stream/replay
  events, reconnect by generation/cursor, download ranged artifacts, cancel,
  and inspect final receipts without entering the AR harness.
- MCP, ACP, OpenAI compatibility, donor compatibility, native API, CLI,
  automation, and future UI are projections of one semantic command/event model
  even when their wire formats differ.

### Acceptance

- Generated documents validate and remain deterministic; example requests pass
  against the production composition rather than only mocks.
- An independent Codex or ordinary program can use every installed authorized
  major capability through one AR address and can recover a durable operation
  after disconnect.
- Unsupported or lossy compatibility mappings fail or direct the client to the
  native contract rather than silently dropping fields.

## Area 9: headless integration and product qualification

### Required profiles

- Source, installed wheel, fresh portable rootfs, and independently relocated
  product.
- Zero GPU, CPU/hosted/CLI-only; single modest GPU; heterogeneous multi-GPU;
  rack-scale contract simulation; real GPU gates when hardware is deliberately
  available.
- Cold and warm operation; mixed chat/model/TTS/Omni/VME/component workloads;
  independent clients; concurrency, quotas, backpressure, cancellation,
  failure, disconnect, restart, update/rollback, and complete shutdown.
- Loopback default plus authenticated non-loopback/TLS or trusted-proxy test;
  invalid credentials, revoked scopes, quota exhaustion, oversized input,
  stalled workers, stale events, and range-transfer failure.

### Evidence

- Functional results and retrieved artifacts; quality/review evidence where
  applicable; exact versions/configuration/hardware; latency percentiles,
  throughput, queues, first progress/token/audio, cost, CPU/RAM/VRAM/I/O,
  cache/memory growth, cleanup, and human intervention.
- No-survivor process/listener/lease/activity checks after cancel, crash,
  update, and shutdown.
- Neutral competitor workflows use the same model/provider/task/machine where
  practical and separate model quality from harness quality. Until these runs
  exist, AR may claim built behavior but not measured superiority.
- When GPUs, credentials, certificates, remote hosts, or third-party services
  are unavailable, finish deterministic local work, preserve one exact bounded
  qualification procedure, mark the evidence gap, and continue. Do not spin or
  weaken the gate.

### Implemented checkpoint, 2026-08-29 (superseded by foundation closure)

Area 9 passes for the implemented CPU-only headless foundation in source, an
isolated no-venv wheel target, an independently relocated rootfs, and a separate
fresh portable lifecycle. Final generation
`AgentRocko-0.1.0-20260829-014249` uses direct CPython 3.14.7 and one 10190
ingress. The fresh profile proves authenticated discovery/contracts, typed GET
queries, 16 concurrent health calls, SSE terminal delivery, verified resumed
artifact ranges, current VME restart semantics, two real starts, native and
legacy shutdown, idempotent stop, and no checked port/process survivor.

Local model/GPU runs remain deferred by user direction; non-loopback TLS is
source-qualified but not rootfs-executed. Pending optional-pack drivers, donor
feature breadth, perceptual output, mixed/rack workloads, and neutral competitor
benchmarks remain later evidence. This checkpoint authorizes no full-product or
superiority claim and begins no visual UI. Read ADR 0040 and
`pre-ui-headless-integration-and-qualification.md`.

ADR 0047 supersedes the immutable generation details above. The current
qualified and visible generation is `AgentRocko-0.1.0-20260829-145430`,
1,249,505,280 bytes, SHA-256
`90452810A9BF70308518F605F91445D90986F46AD7783973EEEE44D2E7092772`.
Its fresh profile reports 40 capabilities, 40 OpenAPI paths, 89 contract
schemas, authenticated streaming-binary artifact resume, two real starts, and
zero checked listener/process survivors. General content-pack drivers,
advanced VME compilation, declared observability adapters, the self-build
promotion handoff, and the explicit package-root split are now implemented.
The GPU/model/perceptual/soak and neutral-benchmark evidence boundaries remain.

## Cross-cutting concepts that must remain represented

These concepts are not all immediate implementation tasks, but the pre-UI
contracts must leave truthful extension points for them:

- **Self-awareness and self-building:** implementation/capability graph,
  structural search, capability gap assessment, isolated candidates, SBOM,
  independent qualification/review, guardian promotion, rollback, restart, and
  continuity. Ordinary discovery never authorizes self-modification.
- **Capsules and user sovereignty:** every orchestrator owns its identity,
  direct chat, workspace, memory, operations, tools/secrets grants, budgets,
  logs, and recovery. Visibility, read, message, and control are separate,
  revocable axes. Main Rocko sees only user-granted status/evidence; shared
  projects exchange versioned artifacts/claims instead of merging contexts.
- **Compaction:** reduce only the model-facing projection. Preserve canonical
  events, workspace/operation state, reviewed memory, and provider-native
  session ownership separately. Use one verified checkpoint algorithm; never
  silently delete middle context or split tool-call/result groups.
- **Historical recall:** per-capsule append-only archives, exact/structured/FTS
  search before optional semantic search, bounded permission-filtered results,
  dated provenance, recall receipts, rebuildable indexes, and no private-capsule
  leakage.
- **Experience replay and skills:** historical solutions remain evidence;
  playbooks remain candidates; qualified skills require explicit triggers,
  dependencies, permissions, resources, evaluation, recovery, provenance,
  versioning, disablement, rollback, and visibility-aware publication.
- **Operations and governance:** dry runs, explicit approvals, config/data/
  retention governance, trace investigation, operator inbox, notifications,
  schedules/events, incident response, canary/shadow/fault-injection evaluation,
  and explainable routing remain based on the same durable event/command plane.
- **Data protection and resilience:** credential vault/secret handles, data
  classification, artifact provenance, license/supply-chain policy, export,
  backup, restore, disaster recovery, offline/degraded operation, retention,
  redaction, and reference-aware deletion.
- **Scale and extensibility:** third-party capability-pack SDK/imports, cost/
  power/thermal policy, multi-user controls if later enabled, remote-node
  federation, and training execution remain later horizons unless separately
  authorized. Their identities, permissions, evidence, and lifecycle semantics
  must not require a second platform.
- **Future UI obligations:** progressive disclosure, accessible keyboard and
  assistive behavior, internationalization-ready text/contracts, responsive
  density, virtualization, detachable live workspaces, preserved selection and
  playback state, and one-action return to a minimal chat-first layout. These
  are requirements for later option exploration, not authorization to start
  visual implementation now.

## Completion rule

Each area freezes a bounded implementation slice, proves focused behavior and
real production composition, checks failure/cancellation/restart/cleanup and
the code-change boundary matrix, updates evergreen documentation, records any
external evidence gap once, and continues. “Close to 10/10” means complete for
the accepted local scope; it does not mean inventing unavailable live evidence
or pulling every later-horizon research item into the current slice.
