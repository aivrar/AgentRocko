# ADR 0030: Normalize product state without creating a second lifecycle owner

- Status: accepted
- Date: 2026-08-28

## Context

Agent Rocko must bring the harness, model runtimes, TTS, Omni/ComfyUI, and VME
under one API and future GUI. The existing code already has strong specialized
authorities: the H3 durable operation graph and hash-linked event store, the H2
resource broker, TTS lifecycle/checkpoint owners, component transactions, and
the first VME project store. Replacing them with a generic mutable `jobs` table
would create competing truth and would erase engine-specific semantics.

The product also lacked two distinct storage contracts. Large immutable media
could not use the 2 MiB harness control-artifact store, while mutable workflow
and project JSON needed atomic compare-and-swap revisions, migration, history,
and recovery. Treating both as files or both as blobs would be unsafe.

## Decision

AR uses a read-only normalized product projection over each registered
specialized operation authority. The common vocabulary is:

`validate`, `dry_run`, `submit`, `admit`, `start`, `progress`, `persist`,
`verify`, `review`, `complete`, `cancel`, `fail`, `recover`, `drain`, `unload`,
and `cleanup`.

The projection exposes full lifecycle steps, stable AR operation/job IDs,
source authority/revision, owner, mode, resource request, attempt, progress,
timeout/cancellation/cleanup truth, outputs, provenance, final receipt, and
safe failure. `unknown`, `indeterminate`, `not_applicable`, and known zero are
different values. H3 events retain their hash-linked authority and are
projected with a monotonic cursor and a generation token. A generation
mismatch returns a replacement snapshot instead of merging stale state.

`ProductOperationProjectionDirectory` refuses operation-ID collisions and is
only a dispatch directory for projections. It cannot transition, persist, or
complete work. The first adapter projects `DurableOperationGraphAuthority` and
`HarnessEventStore`; later TTS, creator, component, and model adapters must
project their owning authorities the same way.

Large outputs use `ProductArtifactStore`, a separate immutable content-
addressed data-plane store. It streams files into SHA-256 blobs, persists a
bounded immutable manifest, verifies blob integrity, serves bounded byte
ranges, records producer/operation/job provenance and parent lineage, holds
explicit owner references and retention, rejects unsafe deletion, and keeps a
deletion tombstone so retrying an exact delete does not duplicate effects.
The small H1 `ImmutableHarnessArtifactStore` remains the control-artifact owner
for graph/context evidence and is not silently repurposed for multi-gigabyte
media.

Mutable workflow/project/job state uses `DurableJobDocumentStore`. Each command
has a stable command ID, expected revision, canonical content hash, atomic
current snapshot, and append-only full revision history. Reused command IDs
return their recorded revision or conflict if the input changed. Explicit
one-version migration handlers, last-known-good marking/recovery, tombstones,
and historical reads are supported. Process-local scratch documents use the
separate `TransientJobDocumentStore`; they are labeled `durable=false` and
cannot be mistaken for restartable state.

The application-service composition can expose normalized operation reads/SSE
and artifact metadata/management through the same authenticated registry.
Bindings remain optional until a real owning runtime is supplied. A remote
binary artifact-content route is not advertised yet; the current service
truthfully reports that in-process ranges exist and `remote_content_path` is
null. The binary route is part of the headless creator/data-plane convergence,
not a fake route-name claim.

## Consequences

- Disconnecting a client or closing a future GUI does not own or cancel a job.
- A timeout remains unknown until an authoritative snapshot is read; it never
  authorizes automatic retry of an effect.
- H3, TTS, components, and future creator workers keep singular transition
  ownership while clients receive one coherent contract.
- Immutable media and mutable project/workflow documents share identities and
  provenance but not mutation rules or storage mechanisms.
- VME's current file-backed project foundation is now a compatibility source
  to migrate behind the generic job-document owner during the creator transfer;
  it must not continue as a parallel writable authority after that cutover.
- Remote raw byte delivery, donor-specific projection adapters, and control
  command adapters remain explicitly downstream work. This ADR does not claim
  those runtimes are integrated.

