# Product state, media, and job-document operations

This is the backend contract for pre-UI Area 3. It describes current source,
not the older portable rootfs.

Principal-scoped artifact tags, collections, notes, and pins are intentionally
not projected here. They are served only through authenticated
`artifacts.read`/`artifacts.manage`; this keeps caller content out of the global
product-state vector while immutable manifests remain available normally.

## Authority map

| Concern | Owner | Product-wide view |
| --- | --- | --- |
| H3 operation/workload transitions | `DurableOperationGraphAuthority` | `DurableGraphProjectionSource` |
| H3 append-only events | `HarnessEventStore` | `ProductEventPage` |
| Large immutable output/media | `ProductArtifactStore` | immutable manifest and byte ranges |
| Mutable durable workflow/project JSON | `DurableJobDocumentStore` | CAS snapshot and revision history |
| Process-local scratch JSON | `TransientJobDocumentStore` | explicit `durable=false` snapshot |
| Small harness control evidence | `ImmutableHarnessArtifactStore` | unchanged H1/H3 reference |
| Aggregate product read | `ProductStateProjection` | bounded typed sections plus a source-native vector watermark |
| Product operation discovery | `ProductOperationProjectionDirectory` plus `ProductOperationIdentityRegistry` | bounded restart-restored dispatch directory; never a transition owner |

Projection directories, HTTP/SSE adapters, future GUI views, and collectors do
not own state transitions.

## Normalized operation truth

Every snapshot contains the complete ordered lifecycle vocabulary, even when a
phase is `not_applicable` or `unknown`. Jobs carry a source revision, attempt,
resource request, provenance, output identities, safe failure, and four-state
truth for progress, timeout, cancellation, and cleanup. There is no numeric
timeout/progress substitute when the source did not observe one.

H3 paging remains bounded by its existing store. The product event cursor is
the H3 sequence. Generation is derived from the exact service/build/instance/
session/operation identity. A reconnect with the wrong generation receives a
replacement snapshot and must discard old projected state before replay.

The application service `operations.read` can return a snapshot plus a bounded
event page and can emit the same page over SSE. An operation is visible only
after its exact projection source is explicitly registered. The directory is
thread-safe and boundedly enumerable; its durable identity registry refuses a
raw operation ID claimed by a different source authority/locator. Production
restart discovery registers durable H3 graphs and the TTS, Omni, Comfy, VME
audio, shared media-audio, and finished-media operation sources through bounded
pages.

The broader `product.state` inventory does not reuse that full diagnostic
contract. It projects a `ProductStateOperationSummary` containing only stable
operation/source identity, state, phase, mode, source coordinates, timestamps,
job/failure/output counts, and a safe failure code. It omits idempotency text,
resource requests, provenance, receipts, and failure messages/details. Those
remain behind the separately authorized `operations.read` capability.

## Immutable artifacts and media

The product store defaults to a 512 GiB per-artifact ceiling, configurable at
construction. Import is chunked at 1 MiB, hashes while writing a private
temporary file, fsyncs, and atomically publishes the canonical path:

`blobs/sha256/<first-two-hex>/<full-sha256>`

Manifest JSON is limited to 64 KiB. Parent lineage is limited to 256 unique
artifact identities. Byte delivery is a verified iterator over a half-open
`[start, end_exclusive)` range with a configurable chunk size no larger than 8
MiB. Bad size/hash, symlinks, non-files, out-of-range reads, metadata changes,
and missing parents fail closed.

The store also exposes a bounded keyset manifest page with a durable inventory
revision read in the same SQLite snapshot. The revision changes when the
current manifest identity set changes, not for reference-only changes, exact
re-imports, or tombstone-only work. Product state projects a least-privilege
artifact summary and deliberately omits the blob path, arbitrary provenance,
arbitrary metadata, references, and bytes.

References bind an artifact to an operation, job, project, component, or system
owner with a purpose and optional `retain_until_ns`. A retained reference
cannot be removed early. Deletion requires exact
`delete:<sha256-artifact-id>` confirmation and is rejected while any reference
or child lineage remains. A durable deletion tombstone makes exact retries
effect-safe. Store schema v3 normalizes parent/child edges into a composite-key
`WITHOUT ROWID` lineage table with a reverse child index, so related reads and
deletion guards do not decode every manifest under a write lock. A separate
artifact-first covering reference index serves reference listing and deletion
guards without scanning the owner-oriented index. V1/v2 lineage migration is
transactional and validated before publication.

Authenticated `artifacts.read` returns the immutable manifest and a truthful
transfer descriptor. `artifacts.content` serves verified bytes through the
shared authenticated boundary as bounded base64 ranges, while the native
binary content route supports verified HTTP byte ranges. `artifacts.manage`
supports verify, add/remove reference, and exact delete through the common
authorization/audit boundary.

## Durable job documents

The durable store uses SQLite `DELETE` journaling, `synchronous=FULL`, foreign
keys, trusted-schema disablement, one immediate transaction per command, and a
bounded canonical JSON snapshot. A document has a stable generation, schema
name/version, monotonic revision, SHA-256 change token, current snapshot,
created/updated time, last-known-good revision, and tombstone state.

Every create/save/migrate/recover/mark-LKG/delete command records its command
identity and input hash beside a complete historical snapshot. Same command ID
plus same input replays the recorded revision; same ID plus different input is
a conflict. Saves require the exact current revision. History and retained
snapshots are the backup set; recovery creates a new revision rather than
rewriting history.

Migrations are explicitly registered, deterministic one-version steps. No
dynamic import, reflection wiring, eval, generic shell, or guessed migration
path is used. Transient documents have a separate bounded in-memory store and
are deliberately lost on process exit.

VME project truth now remains deliberately coordinated between
`AgentRockoVmeProjectStore` for current/named project documents and
`VmeApplicationAuthority` for command, timeline, and stream evidence. Product
state projects VME projects as their own typed collection. It does not force
them into the generic job-document schema, does not add another writer, and
does not use the legacy loopback routes as an authority.

## Aggregate product-state read

`ProductStateProjection` composes one operation provider, one artifact
provider, and explicit supplemental providers for the orchestrator graph,
optional components, private workers, global resources, configured model
routes, VME projects, self-build status, and observability telemetry. Every
section carries availability, freshness, completeness, a safe error code when
needed, and its own generation/revision/sequence/change token where the source
has one.

The providers do not share a transaction or total order. The response therefore
contains a vector watermark and always says `cross_provider_atomic=false`.
Operation and artifact pages advance independently. Supplemental providers use
targeted keyset paging so later pages can read one selected provider without
re-reading unrelated supplemental sources. Limits default to 50 and are capped
at 99, reserving one row of the 100-row source bounds for `has_more` detection.

The operation directory coordinate is a per-process opaque generation plus a
monotonic revision. Membership paging uses a capped in-memory SQLite B-tree, so
a 99-row poll does not sort or hash the complete historical directory. A new
generation on restart prevents revision reuse from looking continuous. A rare
COMMIT-succeeded/return-interrupted registration edge is reconciled by
verifying committed index membership, retaining the matching source map, and
advancing revision once; pre-COMMIT failures roll all three back.
Artifact membership uses its durable SQLite inventory revision. Global
resources return aggregate counts and only the requested lease keyset page in
one SQLite read transaction. An opaque app-lifetime provider generation scopes
the broker revision across reconstruction. That native page uses the revision
as its page-invariant collection coordinate and intentionally omits a redundant
change token; only the compatibility full-snapshot fallback may retain its
safe-summary hash. `GlobalResourceBroker` storage schema v3 keeps
`global_provider_quota_meta.reservation_count` in a singleton row. V0/v1/v2
migration backfills it transactionally, admissions increment it atomically
under the provider-reservation cap, hot snapshot/page reads point-read it
instead of scanning up to 100,000 quota rows, and integrity audit cross-checks
it against the quota table inside one read transaction so concurrent admission
cannot mix audit revisions. Private workers return a durable collection
revision and only the requested rows, decoding bounded JSON after releasing the
read transaction. Orchestrator graph summaries materialize only the requested
page. VME maintains a durable metadata inventory with install-local HMAC IDs;
unchanged project payloads are not reread during normal polling. Its collection
token covers the full bounded safe inventory and truncation truth. Model-route
tokens cover only the published safe route summaries, never hidden endpoint
text. Intentionally unconfigured optional resource/model providers return a
known healthy empty section rather than a false outage.

The shared `product.state` capability is an authenticated aggregate read under
`product-state:read`. Immediate mode returns the snapshot. Streaming mode emits
one `product_state.snapshot` SSE event and completes as
`delivery=replacement_snapshot`; it is not a durable aggregate delta log or a
fabricated replay cursor. Provider failure is isolated to an unavailable
section, response errors remain safe codes, and production writes the provider
identity, exception type, message SHA-256, and message byte length to the local
durable operation debug log best-effort, never raw exception text.
Collection cooperatively checks cancellation/deadline before work, between
operation items, and between provider reads.

`product-state:read` is not an omnibus administrative grant. For an aggregate
read without a targeted provider, the application-service boundary selects
only supplemental providers whose own declared scope is held by the caller.
Core operation/artifact state remains readable when that authorized provider
set is empty. An explicitly targeted provider requires its exact provider
scope and otherwise fails with HTTP 403. An unclassified production provider
is omitted from untargeted aggregation and fails closed with HTTP 503 when
explicitly requested. The projection accepts the already-authorized provider
set as an explicit bounded sequence; it never inspects principals itself.

`product.state.supplemental` is the authenticated narrow continuation at
`GET /api/v1/product/state/supplemental`. It accepts `provider_id`, optional
`after_item_id`, and a 1..99 `limit`, and returns one typed supplemental section
with its health and watermark. It does not recollect operation or artifact
pages. The aggregate route retains its original targeted-provider fields for
first-page and compatibility reads, with the same provider-specific scope
enforcement.

## Current limits and next boundary

- Product operation control remains with specialized authorities; no generic
  transition table was introduced.
- Product state includes global self-build safety/readiness status but no
  bounded candidate inventory; `candidate_inventory_available` remains false.
- The browser has not yet replaced legacy `/api/state` polling with a
  `ProductStateClient`. Notify the user before beginning that UI work.
- Settings and Canvas remain separate durable backend and later UI boundaries.
- The promoted portable rootfs has not been rebuilt for this change.
- No visual UI, GPU/model loading, model inference, second listener, Python,
  venv, or donor-engine execution was introduced or exercised for this area.
