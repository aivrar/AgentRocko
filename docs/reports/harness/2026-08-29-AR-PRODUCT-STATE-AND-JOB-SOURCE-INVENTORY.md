# Agent Rocko Product-State and Job-Source Inventory

- Date: 2026-08-29
- Status: retained pre-implementation inventory with a current superseding
  implementation section
- Scope: current Agent Rocko source, contracts, tests, configuration, and
  planning/decision documents
- Purpose: establish the exact backend sources that may feed one future
  product-state and asynchronous-job read plane before any donor UI is mounted

The inventory, blocker list, and remediation sequence below are retained as
dated research history. They are not current implementation truth. Read
`Superseding implementation status - 2026-08-29` at the end of this file for
the applied backend state.

## Classification legend

- **A — authoritative:** owns durable domain state or domain transitions.
- **P — projection:** read-only view over an authority; it must not transition
  or complete work.
- **T — transient:** process-local or live observation that is not restart-safe
  lifecycle truth.
- **C — CLI-only:** synchronous command observation or output without a served
  asynchronous state provider.

## Current source inventory

| Source/domain | Owning authority/module | Durable store or checkpoint | Current snapshot/read API | Event, cursor, or generation mechanism | Status and identity | Current application-service or served routes | Integration gap for one aggregate read plane |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Normalized product operations **[P]** | `ProductOperationProjectionDirectory`; generic `DurableGraphProjectionSource` in `src/agent_rocko/product_operation_contracts.py` | None. The directory is a process-local dictionary of exact sources. | `snapshot(operation_id)` and `events(operation_id, after_cursor, limit, generation)`; `operations.read` returns a snapshot and bounded event page or streams the same page. | Depends on the registered source. The H3 adapter uses the H3 sequence and an identity-derived generation. | Global `operation_id` is assumed. Common operation states: `queued`, `active`, `paused`, `cancel_requested`, `completed`, `failed`, `cancelled`, `indeterminate`. | `GET /api/v1/operations/{operation_id}` through `operations.read`, including SSE delivery. | The directory has no enumeration, resolver, durable registration, or restart reconstruction. Production creates it empty in `cli.py`; only Comfy and finished-media sources register lazily. The generic H3 adapter exists but is not registered by production composition. Direct reads can return 404 after restart until a domain-specific call warms registration. Separate stores can also accept the same raw operation ID; global uniqueness is not enforced. |
| Harness operations **[A]** | `DurableOperationGraphAuthority` plus hash-linked `HarnessEventStore` | `<state>/harness/events.sqlite3` | Exact durable operation snapshot; harness `status` and `events` actions; bounded stream reads from `HarnessEventStore`. | Monotonic H3 stream sequence. Generation is derived from the exact service/build/instance/session/operation identity. | Identity: service, build, instance, session, and operation. Operation states: `active`, `paused`, `completed`, `failed`, `cancelled`. Workload states: `pending`, `admitted`, `running`, `verifying`, `reviewing`, `cancel_requested`, `completed`, `failed`, `cancelled`. | `POST /api/v1/harness/operations`; related work also enters through `POST /api/v1/harness/chat` and `POST /api/v1/models/inference`. | Strong exact-operation authority and replay already exist, but there is no bounded operation inventory and production does not register `DurableGraphProjectionSource` instances in the normalized operation directory. Model-inference/session work is likewise not discoverable through one aggregate index. |
| Master/sub orchestrators, capsules, goals, and operations **[A]** | `OrchestratorFabric` and `DurableAgentGraphAuthority` over `HarnessEventStore`; self-awareness knowledge uses `ImplementationGraph` and `HistoricalArchive` | Agent graph and operation evidence use `<state>/harness/events.sqlite3`; implementation and history use `<state>/awareness/implementation.sqlite3` and `<state>/awareness/history.sqlite3` | `OrchestratorFabric.snapshot()`, exact capsule read, and exact operation read. Implementation/history expose status, search, describe, and recall operations. | Underlying agent-graph changes are replayed from the harness stream. The public graph snapshot does not expose a bounded aggregate generation/cursor event page. | Graph, capsule, goal, and operation IDs. Capsule kinds: `master_orchestrator`, `sub_orchestrator`, `worker`, `verifier`, `reviewer`. Capsule states: `active`, `waiting`, `paused`, `passivated`, `completed`, `failed`, `cancelled`, `archived`. Goal states: `planned`, `active`, `blocked`, `completed`, `cancelled`. | `GET /api/v1/orchestrators`; `POST /api/v1/orchestrators/actions`; `POST /api/v1/orchestrators/chat`; `GET /api/v1/implementation`; `GET /api/v1/history`. | The graph is authoritative but currently returned as one broad snapshot rather than a bounded portfolio. It has no public graph watermark/event page, and its operations are not registered in `operations.read`. Implementation/history are durable knowledge projections, not asynchronous-job owners. |
| Schedules **[A, embedded]** | `AgentSchedule` inside `DurableAgentGraphAuthority`; `DurableScheduleDispatcher` records dispatch evidence without becoming another scheduler | Same durable agent graph and `<state>/harness/events.sqlite3`; no separate schedule database | Schedules are included in the fabric snapshot and are managed by create, update, and dispatch actions. | Schedule mutation is part of graph replay. Dispatch evidence is appended to the harness event stream. | `schedule_id`, `owner_capsule_id`, `goal_id`; kind `once` or `interval`; `enabled`, `next_due_at_ns`, and schedule `revision`. | Read/manage through the orchestrator routes above. | No standalone bounded schedule query or schedule cursor exists. The aggregate must project graph-owned schedules and must not introduce a second scheduling authority. |
| Model routes, inference, and private workers **[A + T]** | `PrivateWorkerLifecycleAuthority` owns private worker/listener lifecycle. Harness routing owns configured inference routes. Runtime supervisors add live process/device observations. | `<state>/lifecycle/private-workers.sqlite3`; inference/session evidence uses `<state>/harness/events.sqlite3` | `PrivateWorkerLifecycleAuthority.list(include_terminal=...)` and `snapshot(observed_at_ns=...)`; `models.manage` reports configured route/catalog status rather than the complete loaded-worker inventory. | Each worker has an integer generation, but the worker authority has no append-only event page. Live supervisor status has no durable cursor. | `worker_id`, capability, instance, generation. Worker states: `reserved`, `process_live`, `ready`, `loading`, `loaded`, `busy`, `draining`, `unloading`, `stopping`, `stopped`, `degraded`, `quarantined`, `failed`. | `POST /api/v1/models/actions`; `POST /api/v1/models/inference`; worker subsets also appear through `POST /api/v1/omni/actions`, `POST /api/v1/comfy/actions`, and TTS actions. | A durable worker list exists, but there is no common Models/Loaded read route or replay cursor. Supervisor process, device, and memory observations are transient. Installation state belongs to Components, worker lifecycle belongs here, and inference work belongs to H3; an aggregate must compose these without merging transition ownership. |
| Optional components and shared dependency groups **[A]** | `OptionalComponentStateAuthority`; component transaction and pack services perform bounded changes through that state authority | Atomic CAS state at `<state>/components/installed-state.json`; transaction journals under `<state>/components/transactions` | `observe()`/`load()` and component application-service actions for capabilities, first run, catalog, dependency graph, state, plan, and updates. | Monotonic state revision and SHA-256 change token. There is no component event generation/cursor API. | Component/group ID. States: `absent`, `installing`, `installed`, `disabled`, `update_available`, `updating`, `failed`, `removing`. | `GET /api/v1/components`; `POST /api/v1/components/actions`. | State is enumerable, but component transaction/install work is not exposed as a bounded common job/event projection. The aggregate must read the existing state authority rather than treat transaction journals or logs as competing lifecycle truth. |
| Global resources **[A]** | `GlobalResourceBroker` | `<state>/resources/global.sqlite3` | `snapshot()` plus `events(after_sequence, limit)`; the served resource read also includes a live host-counter observation when available. | Broker revision and monotonic event sequence; the source itself has no durable generation token. | `broker_id`, workload, lease, process/activity, and provider-quota identities. Lease states include `active`, `cleanup_required`, `released`, `expired`, and `revoked`. | `GET /api/v1/resources` through `resources.read`, including SSE. | The broker source coordinate remains `{broker_id, revision, sequence}`. The aggregate adapter may scope that revision with an explicitly app-lifetime observation generation, but must not misrepresent it as durable broker history. Host-counter samples are transient observations, not durable resource lifecycle history. |
| Observability **[A, telemetry only]** | `ObservabilityAuthority` | `<state>/observability/observability.sqlite3` | Bounded snapshot, query, events, trace, collector health, and safe log projection. | Durable observability generation and monotonic sequence cursor; collector source cursors have exactly-once fences. | Content-free request, trace, operation, session, capsule, worker, model, job, artifact, component, and other correlation identities; collector state, freshness, and completeness remain explicit. | `GET /api/v1/observability`, including SSE. | This may feed an aggregate telemetry section and correlation links only. It is not lifecycle truth and cannot determine that a job completed, failed, or was cancelled. Missing domain adapters must remain explicitly unavailable. |
| TTS application operations **[A]** | `TtsApplicationOperationAuthority`; private TTS workers retain their own donor job detail. Older TTS lifecycle and bridge checkpoint stores remain library lineage but are not composed into canonical v1 operation reads. | `<state>/jobs/tts-application-operations.sqlite3`, backed by `DurableJobDocumentStore` | Internal exact `require_owned()` read. Public synthesis actions expose status, verification, cancellation, and related donor-job reads; `tts.manage` exposes donor jobs and models. | Durable job-document generation/revision exists internally. The synthesis stream polls the donor and increments a process-local response cursor; that cursor is not durable or restart-replayable. | AR `operation_id`, owner, idempotency key, capability, action, model, and private `donor_job_id`. AR fence states: `reserved`, `completed`, `rejected`, `indeterminate`. | `POST /api/v1/tts/actions`; `POST /api/v1/tts/synthesis`; `POST /api/v1/tts/transcription`. | No `ProductOperationProjectionSource`, no enumerable AR operation list, and no durable product event stream. The aggregate needs an explicit adapter over the AR application-operation document while retaining donor detail as subordinate status, not a competing AR identity. |
| Omni generation and engine management **[A + T]** | `OmniApplicationOperationAuthority`; component state owns installed content, private worker lifecycle owns workers, and the runtime supervisor supplies live device/process observations | `<state>/jobs/omni-application-operations.sqlite3` | Exact `action=operation` projects the durable document. `omni.manage` composes the immutable engine catalog, component state, worker records, placement analysis, MiniMax load/status/confirmed unload, and live runtime status. `omni.generate` cancellation retires only the exact active donor job's contained worker. | Durable job-document generation/revision exists internally, but no operation history/event page or public generation is exposed. | `operation_id`, owner, idempotency key, engine, and donor `job_id`. States: `reserved`, `completed`, `rejected`, `cancelled`, `indeterminate`. | `POST /api/v1/omni/generate`; `POST /api/v1/omni/actions`. | No normalized source, enumeration, or event cursor. The catalog declares streaming/events for `omni.generate`, but its current binding has no stream handler, so it is not a usable shared job stream. Live engine/device status remains transient. |
| Comfy workflows **[A + P]** | `ComfyWorkflowRuntime` and `ComfyWorkflowOperationSource`; private worker lifecycle owns Comfy instances | `<state>/jobs/comfy-operations.sqlite3`, backed by `DurableJobDocumentStore` | Full normalized operation snapshot; exact status, cancel, and events actions; product event projection over job-document history. | Stable job-document generation and revision cursor. Generation mismatch returns a replacement snapshot. | Operation, job, owner, worker/instance, and Comfy prompt IDs. Normalized job vocabulary: `pending`, `admitted`, `running`, `verifying`, `reviewing`, `cancel_requested`, `completed`, `failed`, `cancelled`, `indeterminate`. | `POST /api/v1/comfy/workflows`, including SSE; `POST /api/v1/comfy/actions`. | This is the best-integrated creator source, but it remains exact-ID only. Its projection source registers lazily on submit/status/events, and there is no restart discovery or bounded operation list. Supervisor views are transient. |
| VME projects and timeline **[A]** | `AgentRockoVmeProjectStore` plus coordinating `VmeApplicationAuthority` | Current/named project files under `<state>/projects/vme`, including `current_project.json`; command, stream, and event state in `<state>/jobs/vme-application.sqlite3` | List/load project, revision-checked project commands, timeline read, and bounded timeline events. | Per-project generation and sequence cursor with replacement snapshot on mismatch. Current-project CAS uses a change token; named projects use monotonic revision. | Project key/current-or-name, project revision/change token, and command ID. Command states: `reserved`, `completed`, `rejected`. | `POST /api/v1/vme/projects`; `POST /api/v1/vme/timeline`. Legacy loopback `/api/project/*` routes also remain. | VME has a useful project/event provider but is not a `ProductOperationProjectionSource`. The aggregate should project projects as their own typed collection rather than force them into a job schema, and it must use canonical v1 rather than legacy routes. Planning text that still describes a future `DurableJobDocumentStore` cutover does not match the current coordinated file-plus-SQLite implementation. |
| VME audio and shared media audio **[A]** | `VmeAudioOperationAuthority` and `MediaAudioOperationAuthority` | `<state>/jobs/vme-audio-operations.sqlite3` and `<state>/jobs/media-audio-operations.sqlite3`, each backed by `DurableJobDocumentStore` | Exact `action=operation` projection with revision; dry-run/generate-or-render/recover actions. | Durable job-document generation/revision exists internally, but no list, public generation, or event page is exposed. | Operation, owner, and idempotency identity. States: `reserved`, `completed`, `failed`, `indeterminate`. | `POST /api/v1/vme/audio`; `POST /api/v1/media/audio`. | Neither authority has a normalized source, enumeration, or durable public cursor. |
| Finished media **[A + P]** | `FinishedMediaRuntime` and `FinishedMediaOperationSource` | `<state>/jobs/finished-media-operations.sqlite3`, backed by `DurableJobDocumentStore` | Full normalized operation snapshot plus job-document revision events; exact analyze, submit, status, recover, cancel, and events actions. | Stable job-document generation and revision cursor, including replacement snapshot on generation mismatch. | Operation, job, and owner identity. Normalized job vocabulary: `pending`, `admitted`, `running`, `verifying`, `reviewing`, `cancel_requested`, `completed`, `failed`, `cancelled`, `indeterminate`. | `POST /api/v1/media/finish`, including SSE. | It has the same lazy-registration, restart-discovery, and list gap as Comfy. Its `_active` cancellation map and availability cache are transient and must not become aggregate truth. |
| VME project rendering **[A + P]** | `VmeProjectRenderRuntime` and `VmeRenderOperationAuthority`; the VME project authority remains source-of-truth for project revisions | `<state>/jobs/vme-render-operations.sqlite3`, backed by `DurableJobDocumentStore` | Exact project analyze/submit/operation/recover/cancel/events; verified CAS input probes, AR compiler, H2-contained FFmpeg, output probe, CAS output and receipt. | Stable job-document generation/revision events and replacement snapshots. | Operation, owner, idempotency, exact project revision/change token, and immutable input artifacts. States: `reserved`, `completed`, `failed`, `cancelled`, `indeterminate`. | `POST /api/v1/vme/render`, including SSE. | Production no longer aliases `media.finish`. The operation source is restart-restored but still has no bounded operation-list API; its exact active cancellation map and binary-evidence cache are transient. |
| Immutable finished outputs and media **[A, data plane]** | `ProductArtifactStore` | Content-addressed blobs and SQLite manifests/references under `<state>/artifacts` | Exact `get`, `require`, `verify`, ranged read, references, and related-artifact reads. | Immutable artifact identity and reference records; no artifact list/search cursor. | Artifact ID is content identity. Manifest provenance includes producer operation/job and parent lineage; references bind owners and retention. | `GET /api/v1/artifacts/{artifact_id}`; verified native content route; `POST /api/v1/artifacts/actions`. | The store cannot populate a global Outputs/Library collection because it has no bounded enumeration API. Completed operation documents can expose only the artifact IDs already known through those operations. |
| Self-build candidates **[A]** | `ProductionSelfBuildAuthority` | Candidate journals under `<state>/self-build/production`; assessment/workspace artifacts under the self-build state tree; correlated events in `HarnessEventStore` | Global `status()` and exact `candidate(candidate_id)`; assess, propose, prepare, qualify, review, readiness, and handoff actions. | Candidate journal is durable. Events use the supplied operation ID on the harness stream, but no normalized source registers them. | `candidate_id` and `operation_id`; phase/status is carried by exact candidate, qualification, and review records rather than one aggregate status enum. | `POST /api/v1/self-build/actions`. | No bounded candidate list, normalized operation adapter, or discoverable event stream. Global status does not enumerate current candidates. |
| Product doctor, update projection, and diagnostics **[C]** | `ProductDoctor`, `ProductUpdateProjection`, and `DiagnosticBundleBuilder` | Their source truth remains product manifests, component state, runtime observations, logs, and produced diagnostic files; there is no shared asynchronous operation store | Synchronous CLI observation, plan, or bundle result | No durable job identity, generation, or event cursor | CLI commands only. Legacy `/api/product` serves static product metadata rather than live state. | These are not asynchronous providers. A future server read may project version/update observations, but the aggregate must not present a CLI result as durable job state. |
| Legacy shell connection projection **[T]** | `served_ui._ProjectionStore`, initialized from the reconstructed repository vertical-slice checkpoint and then mutated only in process memory | Initial repository checkpoint only; projection updates/events are not written back | `/api/state` and `/api/events`; optional `/api/update` mutates the local view when explicitly enabled | One connection generation and sequence, plus a bounded in-memory event list. Tests prove projection updates disappear after restart. | One repository operation summary with projected workers, mailboxes, and artifacts | Legacy loopback `GET /api/state`, `GET /api/events`, and optional `POST /api/update`; the current browser polls `/api/state` every ten seconds. | This is not a product-state source. It is a narrow, legacy, transient connection view and must be retired from the browser product-state path. Its in-memory `/api/events` list is not durable history. |

## Authoritative versus transient truth

The future read plane must preserve these boundaries:

- Domain authorities remain the only transition owners. A projection may read,
  normalize, index, and replay; it may not complete, cancel, retry, install,
  schedule, or otherwise transition work.
- `PrivateWorkerLifecycleAuthority`, `OptionalComponentStateAuthority`,
  `GlobalResourceBroker`, the harness/agent graphs, the creator operation
  authorities, VME authority, artifact store, and self-build journals are
  authoritative for their own domains.
- Live supervisor status, host counter samples, caches, active-request maps,
  and browser delivery cursors are transient observations layered over those
  authorities.
- `served_ui._ProjectionStore` is explicitly **not** a product-state source.
- `ObservabilityAuthority`, operation logs, and log-tail projections are
  evidence and telemetry. They are explicitly **not** lifecycle truth and must
  not decide whether work completed, failed, was cancelled, or should retry.

## Minimum composition boundary

The minimum safe boundary is one read-only product-state projection composed at
the existing CLI/service composition root. It should receive explicit provider
interfaces backed by the authorities above; it must not discover modules with
reflection, scrape logs, read donor browser state, or introduce a generic
mutable lifecycle table.

The bounded snapshot should expose typed collections for:

- operations and jobs;
- orchestrators, capsules, goals, and schedules;
- model routes, installed components, loaded/private workers, and capacity;
- global resources and a separately labeled telemetry summary;
- TTS, Omni, Comfy, VME, audio, finished-media, and self-build work;
- VME projects and finished artifact identities where those providers can
  enumerate them honestly.

Every provider contribution should carry an explicit source watermark and
health record, such as:

- source/provider ID;
- source generation, revision, sequence, or change token as applicable;
- freshness and completeness;
- `available`, `partial`, or `unavailable` state;
- a bounded safe error code when the source cannot be read.

The independent source sequences do not form one natural total lifecycle
order. The shared client therefore needs either:

1. an opaque vector cursor containing each source generation and cursor; or
2. a projection-only, exactly-once durable event log checkpointed by
   `{source_id, source_generation, source_cursor_or_revision}`.

If the second form is used, it owns only projection delivery/history. It must
never become another lifecycle owner. Generation mismatch must replace stale
projected state instead of merging it.

The resulting service should be one canonical authenticated application
service, such as `product-state.read`, with a route under `/api/v1` and the
existing first-party `/api/ui/v1` mirror. It should provide one bounded shared
event stream and at most one visibility-aware fallback polling coordinator.
This is a recommended boundary only; no such service is implemented or claimed
by this inventory.

## Hard blockers

1. `DurableJobDocumentStore` supports exact load and bounded per-document
   history, but it has no bounded document enumeration API. This blocks
   restart discovery for TTS, Omni, Comfy, VME/media audio, and finished media.
2. `ProductOperationProjectionDirectory` is process-local and exact-ID only.
   Production starts it empty; only Comfy and finished media lazily register
   sources.
3. Production lacks explicit normalized adapters/registration for H3 harness
   operations, orchestrator operations, TTS, Omni, VME audio, media audio, and
   self-build candidates.
4. There is no global operation-ID namespace or collision fence across the
   independent domain databases, although the projection directory assumes a
   globally unique operation ID.
5. Provider replay semantics are incomplete and heterogeneous: workers and
   components have revisions/generations without event pages; H2 has a
   revision/sequence but no product generation; TTS delivery uses a volatile
   cursor; Omni and the audio authorities do not expose event pages.
6. Self-build candidates and product artifacts have no bounded enumeration
   API.
7. Initial first-party UI sessions currently receive only
   `capabilities:read`, `system:read`, and `system:shutdown`. They cannot read
   operations, resources, orchestrators, components, models, or creator state
   until scopes are deliberately extended for the new read service.
8. The browser shell still polls legacy `/api/state`. No aggregate
   product-state provider, service binding, restart-registration test, or
   browser client exists in the current tree.
9. Documentation needs reconciliation. The foundation product-state document
   still describes the VME job-document cutover as pending and describes H3 as
   the first operation adapter, while current production wiring lazily connects
   Comfy and finished media and does not connect H3 to the directory.
10. Artifact enumeration is absent, so a global finished-output library cannot
    be reconstructed from the artifact store alone.

## Ordered backend remediation sequence

This sequence is deliberately limited to the backend foundation:

1. Add a bounded, schema-filtered, cursor-paginated enumeration API to
   `DurableJobDocumentStore`. Preserve exact document ownership, tombstones,
   generation, revision, and history rules; do not add generic transition
   methods.
2. Make `ProductOperationProjectionDirectory` thread-safe and boundedly
   enumerable. Add explicit restart registration/resolution and enforce one
   global AR operation-ID namespace or an equally explicit namespaced lookup
   contract.
3. Add explicit read-only projection adapters for the real owning authorities:
   H3 harness/orchestrator operations, TTS, Omni, VME/media audio, self-build,
   and any component/model operations that have an actual durable identity.
   Preserve Comfy and finished-media adapters while replacing lazy-only
   discovery with restart-safe registration.
4. Compose and qualify one durable aggregate product-state projection/event
   plane, one `product-state:read` authorization scope, and one canonical
   application service. Test bounded enumeration, provider failure isolation,
   generation replacement, event replay, restart reconstruction, identity
   collisions, concurrency, and retention.
5. Only after the backend read plane is complete should the legacy browser
   polling be replaced with one disposable product-state client. **Tell the
   user before beginning any UI work**, as previously required.

## Evidence and coverage

Primary implementation evidence includes:

- `src/agent_rocko/product_operation_contracts.py`
- `src/agent_rocko/product_application_services.py`
- `src/agent_rocko/job_document_store.py`
- `src/agent_rocko/harness_event_store.py`
- `src/agent_rocko/durable_operation_graph.py`
- `src/agent_rocko/durable_agent_graph.py`
- `src/agent_rocko/orchestrator_fabric.py`
- `src/agent_rocko/durable_schedule_dispatcher.py`
- `src/agent_rocko/private_worker_lifecycle.py`
- `src/agent_rocko/optional_components.py`
- `src/agent_rocko/global_resource_broker.py`
- `src/agent_rocko/observability.py`
- `src/agent_rocko/tts_application_services.py`
- `src/agent_rocko/omni_application_services.py`
- `src/agent_rocko/comfy_workflow_runtime.py`
- `src/agent_rocko/vme_project_store.py`
- `src/agent_rocko/vme_application_services.py`
- `src/agent_rocko/vme_audio_generation.py`
- `src/agent_rocko/media_audio_application_services.py`
- `src/agent_rocko/finished_media_runtime.py`
- `src/agent_rocko/product_artifacts.py`
- `src/agent_rocko/production_self_build.py`
- `src/agent_rocko/product_operations.py`
- `src/agent_rocko/served_ui.py`
- `src/agent_rocko/first_party_ui.py`
- `src/agent_rocko/ui/app.js`
- `src/agent_rocko/cli.py`
- `config/product/application-services.json`

Focused test evidence exists in:

- `tests/foundation/test_product_operation_contracts.py`
- `tests/foundation/test_job_document_store.py`
- `tests/foundation/test_harness_application_services.py`
- `tests/foundation/test_orchestrator_fabric.py`
- `tests/foundation/test_durable_schedule_dispatcher.py`
- `tests/foundation/test_private_worker_lifecycle.py`
- `tests/foundation/test_component_application_services.py`
- `tests/foundation/test_optional_components.py`
- `tests/foundation/test_global_resource_broker.py`
- `tests/foundation/test_observability.py`
- `tests/foundation/test_tts_application_services.py`
- `tests/foundation/test_omni_application_services.py`
- `tests/foundation/test_comfy_workflow_runtime.py`
- `tests/foundation/test_vme_application_services.py`
- `tests/foundation/test_vme_audio_generation.py`
- `tests/foundation/test_media_audio_application_services.py`
- `tests/foundation/test_finished_media_contracts.py`
- the H4/self-build qualification and mediated self-build test suites
- `tests/foundation/test_product_artifacts.py`
- `tests/foundation/test_product_operations.py`
- `tests/foundation/test_served_ui.py`

Relevant decision/planning evidence includes:

- `docs/foundation/product-state-media-and-documents.md`
- `docs/decisions/0030-normalized-product-state-media-and-job-documents.md`
- `docs/decisions/0036-vme-artifact-timeline-and-project-authority.md`
- `docs/decisions/0037-content-free-observability-and-resource-read-plane.md`
- `docs/decisions/0049-unified-ui-information-architecture-and-transfer-gates.md`
- `docs/decisions/0050-first-party-ui-session-and-shared-application-client.md`
- `config/migration/ui-control-transfer-ledger.json`

The existing tests qualify the individual authorities and several exact
projection adapters. They do not constitute an aggregate product-state,
restart-discovery, or cross-provider event-plane qualification.

## Explicit exclusions for this step

- No production code was changed.
- No aggregate provider or service is claimed as implemented.
- Legacy `served_ui._ProjectionStore` is not accepted as a source.
- Observability and logs are not accepted as lifecycle truth.
- No donor UI was transferred, mounted, or modified.
- No browser product-state client work was performed.
- No GPU test, local-model load, model inference test, or donor engine test was
  performed or required for this documentation-only inventory.

## Superseding implementation status - 2026-08-29

This section supersedes the original file-level statement that no aggregate
implementation was claimed. The inventory and gap analysis above are retained
unchanged as research history. The current backend implementation is described
by `src/agent_rocko/product_state.py`,
`src/agent_rocko/product_state_domain_providers.py`, and ADR 0051.

### Implemented boundary

- `ProductStateProjection` now composes one explicit normalized-operation
  provider, one explicit artifact provider, and eight explicit supplemental
  providers. It owns no transitions.
- Production `serve` composes the projection at the CLI root and binds it as
  `product.state` at authenticated `GET /api/v1/product/state` under the one
  `product-state:read` scope. The existing first-party application-service
  mirror uses the same binding.
- Source-specific continuation is separately bound as
  `product.state.supplemental` at authenticated
  `GET /api/v1/product/state/supplemental` under that same scope. It reads one
  supplemental page without recollecting operation or artifact sections.
- Operation and artifact collections use bounded keyset pages. Operation page
  membership is paired atomically with a process-opaque directory generation
  and monotonic revision read with one page from a capped in-memory SQLite
  B-tree. Restart deliberately replaces the generation; no restart-stable
  full-membership hash is claimed. Artifact rows are paired atomically with
  the store's durable inventory revision. Supplemental collections are typed,
  bounded, deterministically ordered keyset pages over one authority
  observation.
- Operation registration reconciles the rare case where SQLite COMMIT succeeds
  but interruption occurs while returning from COMMIT. Verified committed
  membership retains the source map and advances revision once; pre-COMMIT
  failure rolls index, map, and revision back together. Fault-injection tests
  exercise both sides of that boundary.
- The aggregate exposes source-native generation, revision, sequence, and
  change-token coordinates as a vector. It explicitly publishes
  `cross_provider_atomic=false`; it does not invent a total cursor.
- Streaming emits one finite `product_state.snapshot` replacement event and
  completes. No durable aggregate delta log or replay authority is claimed.
- Provider failures are isolated, returned as safe health/error state, and
  reported best-effort to the local durable operation debug log with provider
  ID, exception type, message SHA-256, and message byte length. Raw exception
  text is neither returned nor sent through this broad log sink.
- Native global-resource pages use an opaque app-lifetime provider generation
  plus broker revision as their page-invariant collection coordinate and omit
  a redundant change token. A compatibility
  fallback through the older full snapshot may retain the hash of its published
  safe summary.
- No donor UI, browser product-state client, GPU/model execution, portable
  rebuild, second port, second Python, or venv was introduced by this
  implementation.

### Original blocker disposition

| Original blocker | Current disposition |
| --- | --- |
| 1. No bounded durable job-document enumeration | **Closed.** `DurableJobDocumentStore.enumerate_current(...)` provides bounded schema-filtered keyset pages used by restart restoration. |
| 2. Exact-ID-only, process-local operation directory | **Closed for the production normalized directory.** It is thread-safe, capped, boundedly enumerable, and uses an in-memory SQLite B-tree for atomic keyset pages with a process-opaque generation and monotonic revision. Restart creates a new generation rather than claiming restart-stable membership continuity. It is reconstructed through bounded H3/job-document discovery, while identity claims remain durable. |
| 3. Missing normalized production adapters/registration | **Substantially closed.** Production shares one directory across H3/orchestrator work and the TTS, Omni, Comfy, VME-audio, media-audio, and finished-media adapters. Component/model installation or live status stays in typed supplemental sections rather than being misrepresented as an operation. A self-build candidate inventory remains absent. |
| 4. No global operation-ID collision fence | **Closed.** `ProductOperationIdentityRegistry` durably refuses the same `operation_id` for another source authority/locator, and bounded batch registration is atomic. |
| 5. Heterogeneous provider replay semantics | **Resolved at the aggregate contract, not erased.** Each provider retains only its real coordinates in a vector. The aggregate stream is a replacement snapshot; authorities without durable event pages are not given fabricated replay semantics. |
| 6. No self-build candidate or product-artifact enumeration | **Partially closed.** Product artifacts now have a bounded atomic manifest page and durable inventory revision. Self-build product state honestly exposes only global safety/readiness status with `candidate_inventory_available=false`. |
| 7. First-party session lacks aggregate read scope | **Closed for product state.** The session has the dedicated `product-state:read` scope, without gaining all specialist mutation scopes. |
| 8. Legacy browser polling and no aggregate service | **Backend closed; browser pending.** The projection, canonical service binding, route, scope, schema, and production composition exist. The shell still lacks a disposable `ProductStateClient` and may continue legacy `/api/state` polling until the separately announced UI step. |
| 9. Documentation mismatch | **Closed for the product-state foundation by this superseding section, the updated foundation document, the implementation report, and ADR 0051.** Historical statements above remain intentionally visible as the pre-implementation audit. |
| 10. No artifact collection for an Outputs/Library view | **Closed at the backend identity/manifest layer.** Bounded manifest enumeration and a durable collection revision now exist. Media presentation, search policy, and UI remain later work. |

### Exact implemented supplemental collections

1. `orchestrator-graph`: capsules, goals, teams, and schedules.
2. `optional-components`: optional components and shared dependency groups.
3. `private-workers`: durable private-worker lifecycle summaries.
4. `global-resources`: broker and active resource-lease summaries.
5. `model-routes`: configured worker/reviewer routes without endpoint or
   credential disclosure.
6. `vme-projects`: project metadata with install-local HMAC identities and no
   project names, paths, private namespace material, raw-content equality, or
   content.
7. `self-build`: one global safety/readiness summary, without candidate
   enumeration.
8. `observability-telemetry`: collector and ingest counts explicitly marked as
   telemetry, never lifecycle truth.

Normalized creator and harness work appears in the separate operation section;
immutable output identities appear in the separate artifact section. This
avoids duplicating operation or artifact truth inside supplemental providers.

### Verification update

The integrated focused command was:

`python -m pytest tests/foundation/test_product_operation_contracts.py tests/foundation/test_product_operation_identity.py tests/foundation/test_product_operations.py tests/foundation/test_product_artifacts.py tests/foundation/test_product_artifact_inventory.py tests/foundation/test_product_artifact_lineage_index.py tests/foundation/test_product_state.py tests/foundation/test_product_state_domain_providers.py tests/foundation/test_product_state_contract_schemas.py tests/foundation/test_product_application_services.py tests/foundation/test_application_service_http.py tests/foundation/test_api_contracts.py tests/foundation/test_application_services.py tests/foundation/test_global_resource_broker.py tests/foundation/test_global_provider_quota.py tests/foundation/test_private_worker_lifecycle.py tests/foundation/test_vme_project_store.py tests/foundation/test_vme_application_services.py tests/foundation/test_vme_production.py tests/foundation/test_sqlite_schema_version_guards.py tests/test_cli.py -q`

Final exact result after the latest hardening changes is **288 passed in 20.33
seconds**. The first integrated attempt found one stale catalog-size assertion
after the narrow capability was added; it was corrected from 41 to 42 and now
names `product.state.supplemental` explicitly. Its other 286 tests passed. The
final total includes the later concurrent integrity-audit snapshot regression.

The focused coverage verifies the core projection, all explicit supplemental
providers, schema/runtime agreement, application-service authorization and
finite streaming, HTTP request translation, and production CLI composition.
Artifact-inventory and operation-directory durability/concurrency have their
own focused suites and remain part of the wider root verification.

The hardening audit additionally replaced full aggregate operation snapshots
with least-privilege summaries; removed idempotency/resource/provenance/
receipt/diagnostic text from `product.state`; made global-resource counts and
the requested native lease page one SQLite-snapshot observation; added native
bounded pages for private workers and VME, plus bounded orchestrator summary
materialization; treated intentionally unconfigured resource/model providers
as healthy known-empty state; covered full VME inventory/truncation in its
install-local HMAC token; removed hidden endpoint text from model token
material; exposed every continuation parameter and the narrow supplemental
route in generated OpenAPI; and added cooperative cancellation checks between
operation/provider reads. Artifact schema v3 supplies normalized indexed
lineage and an artifact-first covering reference index, avoiding full manifest
or reference scans for related reads and deletion guards. Resource summaries
omit the private budget and its hash, owner instance, fencing token, and
arbitrary request detail. Full operation diagnostics remain behind
`operations.read`.

Operation registration also reconciles the rare COMMIT-succeeded/return-
interrupted boundary, while native global-resource pages use an app-lifetime
observation generation plus broker revision rather than a redundant page change
token. Global-resource storage schema v3
now maintains a cap-guarded singleton reservation count: v0/v1/v2 migration
backfills it transactionally, admissions update it atomically, hot snapshot and
page reads point-read it instead of scanning up to 100,000 quota rows, and the
integrity audit cross-checks it inside one read transaction so concurrent
admission cannot mix audit revisions.

### Remaining boundaries

- No browser `ProductStateClient` has been implemented. The user must be told
  before that UI work starts.
- No bounded self-build candidate list is claimed.
- No durable aggregate delta log is claimed; the SSE event is one replacement
  snapshot with a vector watermark.
- Settings and Canvas remain later durable backend/UI slices.
- The promoted portable Linux artifact has not been rebuilt for this tranche.
- No GPU, model-load, inference, or donor-engine runtime qualification was
  performed for this CPU-only read foundation.
