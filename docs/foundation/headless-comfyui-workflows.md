# Headless ComfyUI workflows

## Scope and authority

This is the operational contract for the first pre-UI Area 5 transfer. The
authoritative implementation is the typed application-service registry,
`ComfyWorkflowRuntime`, `ComfyWorkflowCatalog`,
`ComfyWorkflowRecoveryJournal`, `ProductArtifactStore`, the H1 private-worker
lifecycle, H2 resources and exact distro containment. ComfyUI is a private
execution engine, not another public product gateway.

The donor evidence is `04-Omni_Studio.md`, `appendices/OMNI-COMPLETE.md`, the
current Omni source under `E:\linux\template\app\apps\Omni_Studio`, and the two
Omni operational/future-enhancer reports named in the design concepts. Donor
facts are migration evidence, not current AR runtime truth.

## Remote and direct entry points

Authenticated remote clients use the one AR ingress and its catalog routes:

- `POST /api/v1/comfy/actions` with scope `comfy:manage`.
- `POST /api/v1/comfy/workflows` with scope `comfy:invoke`.

Trusted in-process callers invoke the same capability bindings. No caller is
given the private Comfy port.

`comfy.manage` actions are:

- `instances`: list currently ready H1 Comfy instances.
- `discover`: return current system statistics, node types and model folders
  without loading weights.
- `start`: validate a strict launch configuration; it is a no-effect plan by
  default and starts only when `dry_run` is explicitly false.
- `stop`: stop one exact managed instance.
- `stop_all`: requires the literal `stop-all-comfy` confirmation.
- `supervisor_status`: return configuration, worker and H2 lease status without
  exposing private addresses through capability discovery.

`comfy.workflows` actions are:

- `analyze`: validate an API-format graph locally and optionally against a live
  node catalog; it never loads weights.
- `compile`: turn a bounded readable node/connection plan into a deterministic
  Comfy API graph against the exact live `/object_info` schema. It resolves
  named outputs, live defaults, dynamic combo/autogrow inputs, type mismatches,
  duplicate ownership, missing required inputs, and cycles without submitting
  the workflow or loading weights. This is the AR-owned adaptation of TQ's
  symbolic Comfy compiler, not a second Comfy gateway.
- `catalog_list`: return one bounded keyset page of reusable workflow metadata;
  graph bodies are omitted from list rows.
- `catalog_get`: return one current reusable workflow and, by default, its
  integrity-verified API graph from the product CAS.
- `catalog_materialize`: require the exact current catalog revision and change
  token, resolve a bounded set of scalar node-input selectors, and return a
  newly validated deterministic API graph and digest. Exact node/input selectors
  are authoritative; title and fixed aliases work only when they identify one
  target. Ambiguous selectors, unknown inputs, duplicate targets, non-scalar
  values, type changes, and graph-edge replacement fail closed. This action
  writes nothing and submits nothing.
- `catalog_save`: create with `expected_revision: 0` or replace one exact
  current revision. The action requires an idempotency key, accepts only an
  inline API graph plus bounded name/description/tags, and returns static node
  classes and recognized safe model references without contacting Comfy.
- `catalog_events`: return bounded generation/revision-aware create, update and
  delete events without workflow content.
- `catalog_delete`: soft-delete one exact revision after literal
  `delete:<workflow_id>:<revision>` confirmation and release its catalog CAS
  retention reference. Exact idempotent replay returns the same tombstone.
- `submit`: require caller-chosen operation and idempotency identities, accept
  only the bounded path-free PNG input bindings described below, recheck live
  node/system truth, reserve durably, then submit once.
- `status`: return the durable normalized operation, optionally refreshing from
  Comfy queue/history/job state.
- `events`: return bounded generation-aware durable operation events.
- `cancel`: persist cancellation intent, then cancel the exact prompt.

The streaming form returns the same normalized events. A lost stream is not
durable truth; clients reconnect with generation and cursor.

## Workflow boundary

Submission accepts only Comfy API graphs. AR bounds JSON size, nesting, item
count and node count, validates node and class identities, rejects missing
graph references and unsafe model paths, and reports the exact node types and
model references. Live validation compares node types with current
`/object_info`. Callers that prefer symbolic authoring can invoke `compile`,
review the returned API graph, and submit that graph through the ordinary
durable path.

AR deliberately does not translate UI-format workflow exports. Conversion must
be an explicit, node-aware future adapter with preservation tests.

## CAS-native PNG workflow inputs

Submission may include `input_artifacts`, an optional array bounded by the
existing maximum workflow-node count. Every exact record contains only an
immutable product `artifact_id`, `node_id`, and `input_name`. The initial
qualified tranche accepts only `LoadImage` with `input_name: image`, and the
original graph input must equal the same artifact ID. Bindings are canonically
ordered into request identity, durable provenance, and terminal lineage.
Duplicate/conflicting selectors, missing nodes, other classes or inputs,
caller paths, filenames, subfolders, URLs, base64, masks, audio/video, and
unknown fields fail before any pin, staging, or private request.

Before staging, AR verifies the product-CAS manifest, complete SHA-256 and
size, exact `image/png` media type, bounded PNG structure, graph target, and
selected ready instance generation. It creates exact operation-owned CAS pins,
then streams verified bytes atomically into a compiler-owned operation
subdirectory beneath that supervisor generation's exact real input root. The
relative name and file name derive only from the operation identity and digest;
callers cannot choose either, and no private path appears in a document,
receipt, response, or log field. Only the bound graph value is replaced with
that compiler-owned relative input name.

Exact idempotent replay neither stages nor submits twice. A definite staging
or rejected-submit outcome first becomes durable failure truth and then removes
only operation-owned staging and exact pins. An ambiguous submit remains
`indeterminate` and retains both for recovery because Comfy may have accepted
the prompt. After durable completion, failure, cancellation, or worker-
generation-change truth, the existing terminal cleanup transition removes only
the operation's derived staging and pins. Restart reconciliation retries
unknown terminal cleanup idempotently. Shared/CAS data are never deleted, and
this adds no second lifecycle, service, port, dependency, model/GPU work, or UI.

## Category-aware model-free requirement readiness

`comfy.workflows` `analyze` preserves the flat `model_references` field for
compatibility and adds a bounded canonical requirement projection. It inspects
only direct inputs of the already bounded API graph. Classification is limited
to the donor's 19 fixed input-name/category mappings, numeric suffix handling,
and explicit class-sensitive clip-vision, latent/upscale,
frame-interpolation, control, patch, spatial-refine, and duration-head rules.
AR does not copy the donor's recursive generic walker, infer a folder from
arbitrary live schema, or inspect unknown non-weight custom fields.

Static analysis performs no filesystem, network, process, model, or weight
operation. It reports safe relative requirement name, category, node, class,
and input selector, plus explicit unclassified weight-looking fields. Unsafe
absolute, drive, traversal, control-character, or oversized names fail closed.
Unclassified weight-looking fields are blockers; non-weight custom settings
remain outside readiness claims.

Live analysis resolves exactly one selected ready instance, reads its existing
`object_info` once, and calls the existing `models(category)` endpoint once for
each distinct recognized category. Catalog rows remain bounded safe relative
names. Comparison is case-insensitive, while matched names retain exact Comfy
display spelling and an honest bounded match count. Missing requirements,
multiple case-insensitive matches, unclassified weight-looking fields, or
missing node types make `execution_ready` false with explicit blocker codes.
This is inventory-name readiness only: no host path, URL, install action, hash,
compatibility, loadability, qualification, model load, or weight access is
claimed. The focused API/runtime gate passes 83 tests plus targeted Ruff.

## Live node-schema search

`comfy.manage` action `node_search` exposes the useful search behavior from the
retained Omni Comfy router without restoring that router or another public
service. The caller must name one exact instance that is already ready. AR then
performs exactly one bounded `/object_info` read and searches class type,
display name, category, description, and aliases case-insensitively. Exact or
fuzzy matches are sorted deterministically before the requested limit is
applied, so result truth does not depend on upstream mapping order.

The query is capped at 160 characters, the public limit at 200 rows, each
projected schema at 256 KiB, and the complete result below the existing 4 MiB
capability response ceiling. Schema projection is off by default; exact lookup
includes it for donor parity. Recognized relative model identifiers may remain,
while drive, UNC, file-URI, and known absolute Unix paths fail closed. This
read-only action does not start an instance, query stats or model inventories,
submit or queue a workflow, load weights, write an artifact, acquire H2, or add
a route, listener, process, dependency, or framework.

The sibling `comfy.manage` action `model_search` is an equally narrow live read.
The caller supplies one exact ready `instance_id`, one safe relative model
folder, an optional query of at most 160 characters, and a result limit from one
to 200. AR performs exactly one `/models/<folder>` request, rejects malformed,
duplicate, absolute, traversal, control-character, or oversized names, sorts
case-insensitively before limiting, and reports catalog, match, return, and
remaining-result truth. Returned names are safe relative Comfy identifiers,
not host filesystem paths. The response makes no size, hash, compatibility,
qualification, loadability, or readiness claim and does not query stats/nodes,
start Comfy, load weights, submit work, write an artifact, or acquire H2.

## Reusable workflow and asset-discovery boundary

Reusable graph bytes are immutable artifacts in AR's one `ProductArtifactStore`.
The dedicated durable catalog stores only current naming, tags, analysis,
artifact identity, revision, generation and idempotency truth. It does not
create a second workflow directory or accept a filename, upload, URL, donor
path, package path or host path. Updating a catalog entry first retains the new
CAS artifact, commits the exact expected document revision, and only then
releases the prior catalog reference; a stale update cannot replace current
truth.

Before creating a new catalog CAS reference, AR writes one hashed exact-owner
intent to the FULL-synchronous SQLite recovery journal beside the catalog
database. Its writer transaction fences catalog mutation and restart
reconciliation. Recovery consults current catalog truth and exact revision
history: a proven committed reference is ensured and preserved, while an
uncommitted reference is removed only by its complete `comfy-workflow:` ID,
expected artifact ID and fixed catalog owner. Missing references remain
missing; recovery never scans or deletes by prefix and never deletes graph
bytes. Replaying recovery after interruption is idempotent.

The same intent binds the nullable exact prior reference for an update and the
exact release reference for deletion. It is resolved only after the target
document outcome is proven and every required inactive reference is released.
Therefore recovery covers power loss before the new reference, between the new
reference and document commit, after an update commit but before prior release,
and after a deletion tombstone but before release. A reference named by the
current active document is never removed. Interrupted exact removal is safe to
replay because absence is already the required result.

Static discovery is deliberately narrower than the donor's broad asset router.
It validates the complete bounded API graph and reports node classes plus
recognized safe model-reference inputs. It does not claim that a referenced
model is installed, crawl Comfy template packages, scan model directories,
download weights, install custom nodes, apply placement, or load a model. Live
`analyze`/`discover` remains the separate exact-instance path when Comfy is
running. The donor preview WebSocket/current-frame routes also remain deferred:
AR does not expose a private Comfy listener or create a second preview stream,
and completed outputs continue to enter the normal product CAS.

Saved-workflow parameterization is likewise narrower and safer than the donor's
combined patch-and-queue route. AR resolves every binding against one exact
catalog snapshot before it copies or changes the graph. The returned source
identity includes workflow, owner, revision, generation, change token, artifact,
and SHA-256 truth; the result includes a canonical materialization digest and
explicit `submitted`, `catalog_mutated`, `artifact_written`, process, weight,
network, and H1/H2 flags, all false. Persistence remains an explicit
`catalog_save`, and execution remains the existing explicit `submit` action.
The bounded in-process transform creates no operation, recovery intent, CAS
reference, worker request, or resource lease.

## Lifecycle and resources

Managed instances use direct `sys.executable`; a venv or another Python is
refused. Production launch requires Linux and an installed, real, non-symlinked
Comfy `main.py`. The closed launch configuration contains an instance ID,
managed private port, stable NVIDIA UUID pool, exact VRAM budget per UUID, CPU
RAM budget, VRAM mode, precision, preview method and pinned-memory policy.

H1 reserves before spawn, attaches exact PID start identity, probes
`/system_stats`, commits ready, and heartbeats. GPU launch cannot occur without
H2 admission. H2 is renewed while healthy and is released only after exact
process cleanup. Recovery reads the durable configuration, checks worker,
listener, process and H2 identity, probes readiness and adopts only the exact
generation. Filtered reconciliation cannot quarantine TTS or another subsystem.

Closing a remote client or future UI never stops a job or instance. Explicit
cancellation, explicit instance stop, idle policy, failure cleanup or whole-
product shutdown owns that effect.

## Operations, outputs and truth states

Submission reserves before the upstream effect. Exact input replay is
idempotent. A missing or lost prompt response is `indeterminate`, not failed and
not retryable. Clients must create a new operation only after separately
deciding that duplicate work is acceptable.

Completed outputs are discovered from history, streamed with a byte ceiling
and SHA-256, checked against media signatures, and atomically admitted into AR's
artifact store. Public results contain artifact identities and provenance, not
donor filesystem paths. Image, audio, video, Comfy `gifs` animation output and
bounded binary MIME are handled. Technical media validation does not imply
visual or listening review.

For PNG output, AR performs a fixed structural probe before publication. The
33-byte signature/IHDR and 12-byte tail are captured from the authoritative
output stream; IHDR fields and CRC are verified, and dimensions, channel
count, alpha-channel presence, and color type become immutable metadata. AR
then walks and hash-reads the entire receipt-bound staged file in bounded
blocks, requires a parsed zero-length IEND at the exact file boundary, and
matches the observed size and SHA-256 to the stream receipt before using any
embedded facts. Within fixed encoded-byte and 4,096-chunk scan budgets, AR
recognizes at most one Comfy `prompt` and one `workflow` `tEXt`, `zTXt`, or
`iTXt` chunk. Recognized chunks require valid CRC, supported bounded
encoding/compression, and duplicate-key-free finite UTF-8 JSON capped at 8
MiB, depth 64, and 250,000 items. A token-content-free lexical pass enforces
the depth and item ceilings before `json.loads`; post-parse traversal cannot
enqueue more values than its remaining budget. Immutable artifact metadata
retains only presence/validity, canonical JSON SHA-256 and byte size, item
count, and maximum depth. Raw or parsed embedded JSON is not separately copied
into metadata, receipt data, or logs; its source bytes remain only inside the
immutable PNG artifact. The output receipt alone reports whether the embedded
`prompt` identity matches the submitted API workflow. This does not decode
IDAT or claim `tRNS` transparency. A completion accepts at most 256 outputs
with one aggregate byte ceiling. The complete batch is staged
and structurally validated before any member is published, and each CAS import
must match the exact size and SHA-256 calculated while streaming. Duplicate
content reuses the singular verified blob; bounded per-output receipts retain
index, safe relative descriptor, and operation-reference identity. A malformed
later PNG or receipt mismatch therefore cannot publish an earlier batch member.
Definite publication or core-document failure removes only artifacts and
references created by that completion attempt. The exact durable save is
replayed/read once after response loss; an ambiguous outcome retains outputs
instead of deleting possibly committed data. The workflow H2 lease is released
only after core completion is durable, with cleanup truth saved separately.
If that release or its follow-up save is interrupted, terminal refresh and
resource reconciliation retry the same deterministic cleanup command and
persist `release_pending` through final known/released truth.

Pending cancellation uses exact queue deletion. Running cancellation uses the
exact job endpoint when available. Global interrupt is refused if there is any
sibling work or the instance is not dedicated.

## Current qualification boundary

The control plane, reusable CAS workflow catalog, strict no-effect saved-graph
materialization, static model-reference discovery, durable operation behavior,
local private API contract, streaming artifact import, direct-Python child
lifecycle, synthetic H2 ownership, restart adoption and exact cleanup are
qualified with CPU/local fixtures. ComfyUI itself
is not bundled or installed by this source slice; no model/GPU workflow or
perceptual review ran. Raw artifact bytes are not yet a public remote data-plane
claim. Those are explicit later Area 5 and Area 8/9 gates, and visual UI remains
excluded.

Nineteen focused catalog/recovery tests cover prepared-only restart, the
new-reference/pre-document crash point, committed-reference preservation and
restoration, interrupted recovery replay, exact-owner conflict fail-closed
behavior, concurrent recovery, and post-commit update/delete release recovery.
They use CPU/static local stores only.

CAS-native PNG-input acceptance passed 27 focused API tests and 52 focused
workflow-runtime tests. The non-launch supervisor staging slice passed 2 tests,
with 1 Windows host-symlink-privilege skip and 4 unrelated deselections.
Targeted Ruff passed. No Comfy process, model, GPU, network, or donor execution
ran.
