# ADR 0053: Durable capsule-owned Canvas authority

Date: 2026-08-29

Status: accepted and source-implemented; keyed browser workspace remains pending

## Context

The donor interfaces contain Canvas-like views, but Agent Rocko cannot retain
TQ's global singleton or copy media, conversations, projects, and logs into a
browser object. Master Rocko and every durable sub-orchestrator need an
independent visual workspace that survives restart and is equally available to
the native UI, CLI, API, automation, and authorized external clients.

Canvas is presentation and reference state. Product artifacts, conversations,
VME projects, operations, and model state already have their own authorities.
The Canvas boundary must point to those owners without becoming a second copy
or transition owner.

## Decision

1. `CanvasAuthority` owns durable per-capsule Canvas documents in
   `<state-root>/canvases/canvases.sqlite3`. It is composed into the existing
   application-service registry and single public ingress on port 10190.
   `canvases.read` serves snapshots, owner directories, and event pages;
   `canvases.manage` serves create, optimistic apply/rename, and lifecycle
   transitions.
2. Every Canvas is identified by `canvas_id`, `owner_capsule_id`, `session_id`,
   optional operation/project scope, name, lifecycle, revision, opaque change
   token, and timestamps. A capsule may own a default Canvas plus additional
   named session, operation, or project Canvases. There is no product-global
   singleton Canvas.
3. A Canvas snapshot contains only bounded presentation and reference data:

   - artifact, document, URL, or small note nodes;
   - immutable artifact identities or explicit document revisions;
   - bounded labels, annotations, provenance labels, and permission labels;
   - edges, groups, layout coordinates, and viewport state.

   It never stores artifact bytes, media payloads, full conversations, logs,
   project documents, prompts, model state, or worker state. URLs are bounded
   HTTP(S) references without user information.
4. Commands are exact and optimistic. Create/apply/lifecycle commands carry a
   globally unique command identity; apply and lifecycle also require the
   current revision and opaque change token. Exact retries return the durable
   receipt. Reuse with another Canvas, action, or immutable input is a conflict,
   including cross-process races. No-op applies preserve the revision.
5. Storage is normalized SQLite with explicit limits for Canvases, nodes,
   edges, groups, group membership, command changes, event pages, retained
   events, command receipts, prepared commands, artifact-outbox rows, and
   deleted tombstones. Create/delete churn therefore cannot grow storage
   without limit. Tombstones are pruned only after artifact cleanup has no
   pending outbox work.
6. Canvas artifact nodes use the product artifact identity and hold explicit
   `owner_kind=canvas` references in `ProductArtifactStore`. Cross-database
   publication uses a durable outbox. A prepared command is verified under a
   Canvas write transaction before external references and the Canvas revision
   are published; reconciliation follows the same lock order, so it cannot
   race an in-flight publisher and remove a newly published reference. Failed
   additions are rolled back, failed removals remain retryable, exact command
   replay finishes pending removals, and startup drains the full bounded
   outbox with a progress check.
7. Authorization remains separate from labels stored for presentation. The
   authority asks an injected hook for `read_content`, `publish_content`, or
   `control_lifecycle` against the exact capsule/session/operation/project
   owner. Production maps the local first-party principal to the bootstrap
   user grant and evaluates explicit live orchestrator visibility grants for
   other principals. Directory pages authorize every returned Canvas rather
   than trusting one representative row.
8. Snapshots are bounded and revision-consistent. Event catch-up is ordered by
   per-Canvas revision and carries an app-lifetime generation. A generation
   change, retained-history gap, or cursor ahead of the current revision
   returns `resync_required` with no partial events and a safe current cursor.
   Events contain affected node/edge/group identities. When one valid command
   implicitly affects more identities than the event detail bound, the arrays
   are deterministically truncated and `changes_truncated` requires a snapshot
   refresh instead of failing the mutation or pretending the list is complete.
9. Rename and viewport-only changes update Canvas metadata in constant work;
   they do not rewrite all normalized nodes, edges, or groups. Record-changing
   commands validate a complete candidate snapshot before one bounded
   transaction publishes the new revision. Pointer motion is not a durable
   command; the future client must coalesce interaction writes.
10. Deletion requires exact confirmation, is terminal, removes presentation
    rows, and schedules artifact-reference release. Archived Canvases cannot be
    edited until reactivated through an authorized lifecycle transition.
11. Startup rejects symlinked/non-regular storage, unsupported or reshaped
    schemas/indexes, and foreign-key corruption. Linux state directories and
    the database are private. SQLite uses full durability, foreign keys,
    trusted-schema disablement, bounded waits, and no memory mapping. No
    background daemon, cache, public listener, Python environment, or donor
    process is introduced.
12. The first-party browser retains its earlier least-privilege scopes until
    the separately announced workspace cutover. That later operation adds the
    Canvas UI scopes, a bounded keyed workspace registry, coalesced writes,
    resync handling, and deterministic disposal. Remote clients can use the
    new routes now when explicitly issued Canvas scopes and object grants.

## Consequences

Canvas is now a real capsule-owned backend service rather than a browser
singleton. The same artifact can appear in Chat, Canvas, Media, and VME without
copying its bytes, while the artifact authority retains deletion safety and
lineage ownership.

Consumers must treat `changes_truncated` or `resync_required` as an instruction
to obtain a fresh bounded snapshot. They must retain returned revision/change
tokens and never manufacture them. A browser renderer remains responsible for
virtualization, coalescing, and disposal; those concerns are not hidden in the
storage authority.

No visual UI, donor controller, GPU dependency, model weight, extra Python,
venv, daemon, or public port is added by this decision.
