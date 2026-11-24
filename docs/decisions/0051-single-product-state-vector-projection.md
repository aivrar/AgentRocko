# ADR 0051: Single least-privilege product-state vector projection

Date: 2026-08-29

Status: accepted and source-implemented; browser consumption remains pending

## Context

Agent Rocko has several durable, specialized authorities rather than one
generic mutable job table. The harness operation graph, creator operation
documents, orchestrator graph, optional-component state, private-worker
lifecycle, global-resource broker, VME project store, product-artifact store,
self-build authority, observability authority, and model-harness configuration
own different kinds of truth and different source coordinates.

A unified dashboard and independent remote clients need one bounded read, but
the read must not become a second transition owner. The authorities do not
share a transaction or a natural total event order. Treating their revisions
as one integer cursor would invent ordering and restart semantics that the
sources do not provide.

The boundary also has to remain lean and least-privileged. It must not expose
donor endpoints, credentials, local file paths, project names, objectives,
schedule payloads, private prompts, raw telemetry, or unrestricted authority
mappings merely because a source can return them.

## Decision

1. `ProductStateProjection` is the only aggregate product-state composition.
   It is a stateless read model and has no create, update, cancel, complete,
   retry, scheduling, installation, or cleanup method. Every transition stays
   with its existing domain authority.
2. The canonical aggregate capability is `product.state`, served as
   authenticated `GET /api/v1/product/state` with the one
   `product-state:read` scope. The first-party `/api/ui/v1` transport mirror
   reaches the same application-service binding; it is not a browser-specific
   business API. Source-specific continuation uses the companion
   `product.state.supplemental` capability at authenticated
   `GET /api/v1/product/state/supplemental` under the same read scope. It
   returns exactly one supplemental page without recollecting operation or
   artifact sections.
3. The projection accepts exactly one operation provider, one artifact
   provider, and an explicit, uniquely named sequence of supplemental
   providers. Production composes:

   - `product-operation-directory` for registered normalized operations;
   - `product-artifact-store` for immutable output summaries;
   - `orchestrator-graph` for capsules, goals, teams, and schedules;
   - `optional-components` for components and shared dependency groups;
   - `private-workers` for durable worker lifecycle summaries;
   - `global-resources` for broker and active-lease summaries;
   - `model-routes` for configured worker and reviewer routes;
   - `vme-projects` for a content-free VME project inventory;
   - `self-build` for bounded global self-build status; and
   - `observability-telemetry` for aggregate collector health and ingest
     counts, explicitly labeled as telemetry rather than lifecycle truth.

4. Every section has an independent health record and provider watermark.
   Watermarks retain only coordinates that the source actually owns:
   generation, revision, sequence, change token, and per-item coordinates.
   `ProductStateVectorWatermark` is the sorted collection of these independent
   watermarks. It is not converted into one aggregate cursor.
5. Atomicity is provider-local and deliberately limited. The process-local
   operation directory reads its generation-scoped monotonic revision and one
   page from an in-memory SQLite B-tree under one lock. A restart creates a new
   opaque directory generation, so a reused or lower revision cannot look
   continuous. Each returned operation keeps its own durable source
   coordinates. The artifact store reads its durable inventory revision and
   manifest page in one SQLite snapshot; schema v3 maintains normalized indexed
   lineage and an artifact-first covering reference index so related reads and
   deletion guards do not scan all manifests or references. The global-resource
   provider obtains revision, aggregate counts, and only the requested lease
   page from one SQLite read transaction. An opaque app-lifetime observation
   generation scopes the broker revision across provider reconstruction. The
   native page uses that revision as the page-invariant collection coordinate
   and does not invent a redundant change token; a compatibility fallback may
   retain a safe-summary hash from the older full snapshot. Broker storage
   schema v3 maintains the
   cap-guarded reservation count in one singleton row, so hot snapshot/page
   reads point-read the count rather than scanning the bounded quota table;
   migration is transactional and integrity audit cross-checks the count with
   every audit row inside one read transaction.
   Private-worker pages likewise pair a
   durable collection revision with a bounded keyset page, while orchestrator
   summary conversion materializes only the requested page. VME uses a durable
   derived metadata inventory and rereads project payloads only when bounded
   source fingerprints change. Other supplemental adapters derive a typed
   bounded page from one authority observation. The aggregate always publishes
   `collection.cross_provider_atomic: false`; it never claims a transaction
   across authorities.
6. Paging is bounded keyset paging, never an unbounded all-product response.
   Operation, artifact, and supplemental limits default to 50 and are limited
   to 99 items, leaving one item of the underlying 100-item provider bound for
   `has_more` overfetch. Operation and artifact cursors advance independently.
   An initial untargeted read returns the first page of each supplemental
   provider. A caller can provide `supplemental_provider` alone for only that
   provider's first page. Later pages should use
   `product.state.supplemental` with `provider_id`, `after_item_id`, and
   `limit`, avoiding redundant core-section reads. The aggregate route retains
   its paired `supplemental_after` compatibility contract. An unpaired cursor
   or unknown provider is rejected.
7. Provider failures are isolated. A failed provider becomes an unavailable
   section with an approved safe error code while readable providers remain in
   the snapshot; aggregate health becomes partial or unavailable accordingly.
   Exception text is not copied into the returned contract. At production
   composition, provider exceptions are sent best-effort to the local durable
   operation debug log with provider identity, exception type, message SHA-256,
   message byte length, and observation time. Raw exception text is not logged
   through this broad boundary. A logging failure cannot fail the read.
   A deliberately unconfigured optional resource or model-route authority is
   instead a known available/complete empty section with a stable
   `configured-off` token; normal lean startup does not degrade aggregate
   health.
8. Supplemental output uses immutable typed summary classes and named field
   selection. Raw authority mappings are never passed through. In particular:

   - artifact summaries omit storage paths and arbitrary manifest metadata;
   - orchestrator summaries omit names, objectives, payloads, member lists,
     project lists, and capability lists, retaining only approved identifiers,
     states, revisions, times, and counts;
   - component summaries omit install references, readiness paths, and failure
     detail;
   - worker summaries omit process IDs, listener endpoints, and failure text;
   - resource summaries omit the private budget, budget hash, owner instance,
     fencing token, and arbitrary request payloads;
   - VME project names are represented by restart-stable install-local HMAC
     item identities and are explicitly marked as not included; the private
     namespace key, raw names, paths, recovery sources, raw content, and
     content-derived equality tokens never enter product state;
   - self-build output exposes policy/dependency hashes and policy booleans,
     not candidate contents;
   - telemetry exposes counts, health, generation, and a deterministic change
     token, not collector identities, source cursors, errors, or payloads; and
   - model routes expose role, provider, model, privacy, and only a boolean
     indication of a remote endpoint, never the endpoint or credential.

   The operation inventory exposes `ProductStateOperationSummary`: operation
   and source identities, source coordinates, mode/state/phase, timestamps,
   job/failure/output counts, and a stable failure code only. It never bulk-
   returns caller idempotency text, job resource requests, provenance,
   receipts, or diagnostic messages/details. The full
   `ProductOperationSnapshot` remains available only through the separately
   authorized `operations.read` capability.

   VME's provider token covers the complete bounded safe metadata inventory
   plus source-truncation truth, so off-page add/delete changes remain visible.
   Private workers publish their durable collection revision and safe
   per-worker summary hashes. Optional-component collection tokens cover the
   complete public catalog summary, including off-page changes. Model-route
   tokens hash only the published safe summary and never hidden endpoint text.

   The operation directory reconciles the rare edge where SQLite committed a
   registration batch but interruption occurred while returning from COMMIT.
   It verifies committed membership before retaining the source map and
   advancing the monotonic revision, preserving index/map/revision agreement;
   failures before commit roll back all three.
9. Streaming is a finite replacement delivery. One streaming call collects
   one snapshot, emits exactly one `product_state.snapshot` event at delivery
   sequence 1, and completes with `delivery: replacement_snapshot` plus the
   vector watermark. This is useful over SSE but is intentionally not a
   durable aggregate delta log, replay cursor, or subscription. Source-native
   exact event APIs remain available where their authorities provide them.
   Immediate, streaming, and narrow supplemental collection observe request
   cancellation/deadline before collection, between operation items, and
   between provider reads.
10. This slice adds no listener, daemon, interpreter, environment, frontend
    runtime, or UI authority. It remains behind Agent Rocko's single ingress on
    port 10190 and its direct product-owned CPython 3.14.7, with no default
    virtual environment. No donor UI or browser product-state client is added
    by this decision.

## Consequences

Remote clients and the future unified shell can read the same bounded,
least-privilege snapshot without scraping logs, polling donor UIs, or knowing
each authority's private storage layout. A slow or broken optional provider no
longer erases healthy provider truth, and each response states its freshness,
completeness, availability, and consistency limits.

Consumers must treat a later snapshot as a replacement informed by its vector
watermark, not apply it as a globally ordered delta. A caller paging one
provider may observe legitimate changes in another provider between requests;
the contract makes that fact explicit instead of hiding it.

The finite stream avoids a new durable aggregate event owner and the retention,
deduplication, replay, and cross-source ordering complexity that would follow.
If a future use case proves that a durable projection-delivery log is needed,
it requires a separate decision and must remain a projection-only log.

The self-build section does not enumerate candidates. The browser shell does
not yet consume `product.state`; Settings and Canvas remain separate durable
backend and UI slices. The promoted portable image has not been rebuilt for
this change, and no GPU, model-load, inference, or donor-engine qualification
is claimed here.
