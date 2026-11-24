# Agent Rocko Product-State Foundation Implementation Report

- Date: 2026-08-29
- Status: backend source-implemented; post-hardening integrated verification
  passed with 288 tests
- Scope: the canonical `product.state` read projection and production
  composition, before browser or donor UI work
- Governing decision:
  `docs/decisions/0051-single-product-state-vector-projection.md`

## Result

Agent Rocko now has one bounded, least-privilege product-state projection over
the existing specialized authorities. It is available through the shared
application-service registry as `product.state`, at authenticated
`GET /api/v1/product/state`, under the single `product-state:read` scope. The
same registry remains reachable through the first-party transport mirror; no
parallel UI API was created.

The same scope also authorizes `product.state.supplemental` at
`GET /api/v1/product/state/supplemental`. That narrow capability continues one
supplemental provider without redundantly recollecting operation or artifact
pages.

The projection is deliberately read-only. It does not become a job,
orchestrator, component, worker, resource, project, artifact, self-build, or
telemetry transition owner. It returns a vector of provider-native
watermarks, not an invented global generation or cursor, and marks every
snapshot `cross_provider_atomic: false`.

This implementation did not add or transfer UI. It did not add a port,
process, Python, virtual environment, frontend runtime, GPU action, model load,
inference action, or donor-engine action.

## Production composition

`src/agent_rocko/cli.py` creates the projection during the canonical `serve`
composition and passes it to
`build_core_product_application_services(...)`. The composition uses the same:

- `ProductOperationProjectionDirectory` and durable
  `ProductOperationIdentityRegistry` shared by harness and creator runtimes;
- `ProductArtifactStore` shared by creator application services;
- `OrchestratorFabric`, optional-component state, private-worker lifecycle,
  global-resource broker, VME project store, production self-build authority,
  observability authority, and optional model harness already owned by AR; and
- comprehensive local `OperationDebugLog` used elsewhere in the product.

The canonical catalog entries are `product.state` for immediate/streaming
aggregate reads and `product.state.supplemental` for immediate source-specific
continuation. Both require `product-state:read` and remain behind the single AR
listener on port 10190. The slice stays within direct product-owned CPython
3.14.7 and adds no default venv.

## Implemented providers and exact exposed domains

| Provider | Typed product-state content | Watermark retained | Deliberate boundary |
| --- | --- | --- | --- |
| `product-operation-directory` | Bounded least-privilege `ProductStateOperationSummary` rows for every exact source registered in the shared directory | Per-process opaque directory generation plus monotonic revision, and each operation's source generation, revision, and event sequence | Full snapshots, idempotency text, resource requests, provenance, receipts, and diagnostic text remain behind `operations.read`; each source authority still owns transitions and exact event history |
| `product-artifact-store` | Immutable output identity, hash, size, media type, creation time, producer, operation/job links, and parent artifact IDs | Durable inventory revision plus each artifact's content hash | Storage path, arbitrary provenance, arbitrary metadata, references, and bytes are not returned |
| `orchestrator-graph` | Capsules, goals, teams, and schedules | Graph ID/generation, graph revision, and per-entity revision | Names, objectives, schedule payloads, member/project/capability lists, and private graph detail are omitted |
| `optional-components` | Components and shared dependency groups with state and bounded booleans/counts | Component-state revision and change token | Install references, filesystem paths, failure detail, and raw catalog/state mappings are omitted; catalog drift is reported partial/stale |
| `private-workers` | Worker, component, capability, operation, state, generation, update time, warm policy, support flags, cleanup verification, and failure presence | Durable collection revision plus per-worker generation and a hash of the published safe summary | PIDs, listener addresses, credentials, process state, and failure text are omitted; source pages decode only returned rows after releasing the read transaction |
| `global-resources` | Broker counts and active resource-lease summaries | Opaque app-lifetime provider generation, one SQLite-snapshot broker revision, and per-lease broker revision; the native page omits a redundant provider change token | Private budget content/hash, owner instance, fencing token, terminal reason, and arbitrary request detail are omitted; an intentionally unconfigured broker is healthy known-empty state; the compatibility full-snapshot fallback may retain a safe-summary hash |
| `model-routes` | Worker/reviewer role, provider ID, model, privacy policy, and `remote_endpoint` boolean | Deterministic change token over only the published safe route summaries | Endpoint text and credentials are neither returned nor hashed; an intentionally unconfigured model harness is healthy known-empty state |
| `vme-projects` | Current/named project kind, availability, revision, size, modified time, and recovery flag | Durable metadata-inventory revision/token, including truncation truth, plus per-project safe metadata token | Project identities are install-local HMAC values; names, namespace key, paths, recovery sources, raw content equality, and content are omitted |
| `self-build` | Global readiness/qualification status, build ID, dependency-lock hash, policy hash, and fixed safety-policy booleans | Build generation and dependency-lock change token | Candidate contents and candidate list are not exposed; `candidate_inventory_available` is truthfully `false` |
| `observability-telemetry` | Collector health/freshness/completeness counts and accepted/dropped/rejected ingest counts | Observability generation and a deterministic hash of the typed count summary | Collector IDs, error text, source cursors, logs, prompts, and payloads are omitted; output says `telemetry_only: true` and `lifecycle_truth: false` |

The production operation directory is populated through bounded restart
discovery and ongoing registration by the existing normalized sources. These
currently include durable H3 operation graphs and the AR-owned TTS, Omni,
Comfy, VME audio, shared media-audio, and finished-media operation adapters.
The durable identity registry refuses one `operation_id` being claimed by a
different source authority/locator.

VME projects remain a typed project collection rather than being forced into a
generic job schema. Their coordinated AR authority continues to use the
current/named project store plus its application-operation database; there is
no planned dual-writer cutover in this implementation.

## Read and paging contract

`ProductStateReadRequest` has independent controls:

- `operations_after` and `operations_limit`;
- `artifacts_after` and `artifacts_limit`; and
- `supplemental_provider`, `supplemental_after`, and `supplemental_limit`.

All limits default to 50 and permit 1 through 99. The underlying operation,
artifact, and native supplemental page bounds are 100; the projection uses the
extra row only to decide `has_more`. IDs are ordered deterministically and
pages use keyset cursors, so later pages do not pay offset-scan cost or require
re-sorting the full source inventory.

An untargeted read returns the first page of each configured supplemental
provider. Supplying `supplemental_provider` alone returns only that provider's
first page. The preferred continuation uses `product.state.supplemental` with
`provider_id`, optional `after_item_id`, and `limit`; it reads no operation or
artifact rows. The aggregate route retains paired `supplemental_after`
compatibility. An unpaired cursor and unknown provider ID are rejected as
`product_state.invalid_request` at the application-service boundary.

The snapshot contains provider health with separate availability, freshness,
and completeness truth. `has_more` makes a healthy page partial rather than
pretending the provider is complete. Zero revisions are valid where an owning
authority starts at revision zero. Every section and the vector watermark are
validated to contain exactly the same provider identities and item identities.

## Consistency and watermarks

There is intentionally no cross-provider transaction:

```text
product state snapshot
  operations  -> process generation/revision + per-operation source coordinates
  artifacts   -> durable artifact-inventory revision + content identities
  supplemental provider A -> its generation/revision/sequence/change token
  supplemental provider B -> its generation/revision/sequence/change token
  ...
```

The operation directory keeps a capped in-memory SQLite B-tree and returns one
keyset page with a process-local opaque generation and monotonic revision from
one lock acquisition. A restart replaces the generation, so revision reuse or
regression cannot look continuous. A normal 99-row poll does not sort/hash all
historical membership. Individual operation snapshots are then read from their
own authorities and retain their own source coordinates; the response does not
claim that independent operations changed in one transaction.

The artifact store reads its inventory revision and keyset manifest page in
one SQLite snapshot. Its schema migration establishes a durable singleton
inventory revision. The revision advances when the current manifest set gains
or loses an identity; reference changes, exact re-imports, and tombstone-only
work do not falsely change collection membership.

Supplemental adapters select explicit fields into immutable summaries and page
them deterministically. Orchestrator summaries convert only the requested page
from the authority's already ordered graph snapshot. Global resources capture
broker meta, aggregate counts, and only a bounded native lease page inside one
SQLite read transaction. An opaque app-lifetime provider generation prevents
provider reconstruction or a restored database from looking like uninterrupted
revision continuity. The broker revision is the native page's invariant
collection coordinate, so that page omits a redundant change token; only the
compatibility full-snapshot fallback may retain a safe-summary hash. Broker
storage schema v3 maintains singleton
`global_provider_quota_meta.reservation_count`; transactional v0/v1/v2
migration backfills it, admissions update it atomically under the cap, and
integrity audit cross-checks it against quota rows inside one read transaction.
Hot `active_lease_page()`
and `snapshot()` reads point-read that count rather than scanning as many as
100,000 quota rows. Private workers return a durable collection revision
with a bounded native keyset page, and decode only those returned snapshots
after releasing the read transaction. VME reconciles a durable derived metadata
inventory, rereading project JSON only for bounded changed or recovery
candidates; install-local HMAC identities prevent names, paths, private
namespace material, and raw-content equality from crossing the projection
boundary. Its collection token covers the full bounded safe inventory,
including off-page membership and truncation. Model-route tokens cover only
returned safe summary fields.
The response records the start and completion times and always publishes
`cross_provider_atomic: false`.

## Streaming behavior

The streaming handler is finite by design:

1. validate the same bounded request used by the immediate read;
2. collect one product-state snapshot;
3. emit one `product_state.snapshot` event at stream sequence 1; and
4. complete with `delivery: replacement_snapshot`, delivered-event count, and
   the vector watermark.

This is an SSE transport for one replacement snapshot, not a fabricated
aggregate delta log. It has no aggregate replay cursor, resume claim, or
cross-source total order. Exact durable event streams remain with the
individual authorities that actually own them.

## Robustness, resource control, and failure behavior

- Contracts are frozen dataclasses with constructor validation for types,
  sizes, enumerations, identifiers, health combinations, paging consistency,
  provider uniqueness, watermark consistency, and collection timestamps.
- The provider set is explicit and bounded. There is no module discovery,
  reflection wiring, log scraping, donor-browser scraping, or raw mapping
  pass-through.
- Provider order and item order are deterministic. The operation directory
  publishes its source map and capped SQLite membership index as one bounded
  registration batch and preserves their agreement across rollback and the
  post-commit exception edge. Its opaque process generation plus monotonic
  revision is the published directory coordinate; it does not compute a
  restart-stable full-membership hash.
- The rare SQLite edge where COMMIT succeeds but interruption occurs while the
  wrapper returns is reconciled explicitly: committed membership is verified,
  the source map is retained, and revision advances once. A pre-COMMIT fault
  rolls index/map/revision back together. Focused fault-injection tests cover
  both sides of the commit boundary.
- Operation registration and persistent identity claims use bounded batches.
  H3 restore enumerates operation streams without replaying every historical
  event during discovery; exact graph verification remains deferred until the
  operation is read.
- Artifact and durable job-document discovery use bounded keyset database
  pages. Artifact store schema v3 maintains normalized indexed lineage and an
  artifact-first reference index, avoiding manifest/reference scans during
  related reads and deletion guards. Product-state reads do not load media
  bytes or artifact blobs.
- Global-resource schema v3 turns provider-reservation count into an explicit
  singleton invariant. Admissions update it in the same cap-guarded
  transaction; startup migration validates it, and the integrity audit checks
  all rows and the counter in one read transaction. Product-state hot reads
  therefore avoid a quota-table count scan without false concurrent mismatch.
- A failed operation item is omitted with an explicit omitted count and a safe
  code. A failed provider becomes an unavailable section while healthy
  providers remain readable. Aggregate health becomes partial or unavailable
  from the provider health vector.
- Returned errors never contain caught provider exception text. Production
  sends provider ID, exception type, message SHA-256, message byte length, and
  observation time to the local durable operation log. Raw exception text is
  not logged through this broad sink. The reporting call is best-effort and its
  own failure is isolated from the user read.
- Optional components report catalog drift as partial/stale. Telemetry reports
  unhealthy or incomplete collectors as partial and never promotes telemetry
  into lifecycle authority.
- The application service and projection check cancellation/deadline state
  before collection, between operation items, and between providers. One
  already-running bounded legacy authority query may still finish before the
  next cooperative check.
- Intentionally unconfigured global-resource and model-route authorities are
  available/complete empty state with stable `configured-off` tokens; lean
  startup is not misreported as a provider outage.

These choices are intentionally plain. They use typed adapters, locks, keyset
queries, SQLite snapshots, immutable values, and explicit validation rather
than dynamic or precarious coordination code.

## Published contract and repository evidence

The runtime values are covered by Draft 2020-12 schemas at
`contracts/product/product-state-snapshot.schema.json` and
`contracts/product/product-state-supplemental-snapshot.schema.json`. The
catalog and native API generator include both product-state capabilities through
`config/product/application-services.json`. The stored OpenAPI and API manifest
were regenerated after the aggregate and narrow query fields, exact response
schema references, and native continuation examples settled; their
deterministic contract suite is green.

Focused repository tests cover:

- independent operation/artifact keyset pages, generation-scoped operation
  directory revisions, vector watermarks, collection non-atomicity, artifact-
  field redaction, least-privilege operation summaries, cooperative
  cancellation, operation-item omission, provider isolation, maximum
  overfetch, immutable contracts, deterministic concurrent reads, duplicate
  provider rejection, and provider-count bounds in
  `tests/foundation/test_product_state.py`;
- all eight supplemental production provider shapes, forbidden private fields,
  teams, safe model-route tokens, private-worker update sequences, VME
  collection tokens, targeted first/later pages, unknown providers, failure
  isolation, concurrent stable ordering, configured-off providers, component
  catalog drift, and telemetry change tokens in
  `tests/foundation/test_product_state_domain_providers.py`;
- least-privilege authorization, immediate aggregate and narrow supplemental
  reads, finite replacement streaming, cancellation, invalid requests, unknown
  providers, and cursor pairing in
  `tests/foundation/test_product_application_services.py`;
- the published schema itself and a nonempty operation/artifact runtime
  snapshot against that schema in
  `tests/foundation/test_product_state_contract_schemas.py`;
- production CLI composition of the eight supplemental providers and the
  provider-failure log sink in `tests/test_cli.py`;
- durable artifact inventory migration, revision semantics, restart behavior,
  transaction rollback, concurrency, future-schema refusal, and atomic page
  behavior in `tests/foundation/test_product_artifact_inventory.py`; and
- bounded operation-directory batch registration, indexed atomic pages,
  generation-scoped revision changes, durable identity collision
  refusal, restart discovery, and concurrency in the product-operation and
  job-document projection suites; and
- one-transaction global-resource snapshot/page/audit consistency, app-lifetime
  generation-scoped native revision coordinates without a redundant change
  token, compatibility fallback,
  schema-v3 reservation-count migration/cap/integrity invariants, and rollback
  in `tests/foundation/test_global_resource_broker.py` and
  `tests/foundation/test_global_provider_quota.py`.

The post-hardening integrated focused command is:

`python -m pytest tests/foundation/test_product_operation_contracts.py tests/foundation/test_product_operation_identity.py tests/foundation/test_product_operations.py tests/foundation/test_product_artifacts.py tests/foundation/test_product_artifact_inventory.py tests/foundation/test_product_artifact_lineage_index.py tests/foundation/test_product_state.py tests/foundation/test_product_state_domain_providers.py tests/foundation/test_product_state_contract_schemas.py tests/foundation/test_product_application_services.py tests/foundation/test_application_service_http.py tests/foundation/test_api_contracts.py tests/foundation/test_application_services.py tests/foundation/test_global_resource_broker.py tests/foundation/test_global_provider_quota.py tests/foundation/test_private_worker_lifecycle.py tests/foundation/test_vme_project_store.py tests/foundation/test_vme_application_services.py tests/foundation/test_vme_production.py tests/foundation/test_sqlite_schema_version_guards.py tests/test_cli.py -q`

Final exact result: **288 passed in 20.33 seconds**. The first integrated
attempt exposed one stale catalog-size assertion after adding
`product.state.supplemental`; that assertion was corrected from 41 to 42 and
now also names the new capability explicitly. Its other 286 tests passed. The
final total also includes the subsequently added concurrent integrity-audit
snapshot regression.

## Honest remaining limits

1. The browser still lacks a disposable `ProductStateClient` and therefore
   does not yet consume this new service. Before any browser or donor UI work
   begins, the user must be told as requested.
2. The self-build provider reports global safety/readiness status only.
   `candidate_inventory_available` is `false`; there is no bounded candidate
   list in product state.
3. The finite SSE response is a replacement snapshot, not a durable aggregate
   delta/event log. This is intentional, not an unimplemented cursor claim.
4. Settings and Canvas need their own durable backend contracts and later UI
   integration; they were not folded into product state.
5. The promoted portable Linux image has not been rebuilt for this tranche.
   Current source implementation and source tests must not be confused with a
   newly promoted artifact.
6. No GPU, model-load, inference, Comfy execution, TTS synthesis, Omni
   generation, VME render, or other donor-engine runtime test was performed or
   required for this CPU-only product-state foundation.
7. A product-state read collects providers sequentially and can legitimately
   observe different instants. Cancellation is checked between bounded reads,
   but one already-running legacy authority query is not interrupted inside
   SQLite. Consumers must use health and vector watermarks, and must replace
   rather than merge stale aggregate snapshots.

## Next boundary

With the exact post-hardening integrated result recorded, the next product-state
step is the browser client that replaces legacy `/api/state`
polling. That is UI work and must not begin without first notifying the user.
Durable Settings and Canvas remain later foundations. No part of this report
authorizes donor UI transfer, GPU/model qualification, or a portable rebuild.
