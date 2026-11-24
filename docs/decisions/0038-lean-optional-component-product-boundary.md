# ADR 0038: lean optional-component product boundary

## Status

Accepted for the pre-UI backend on 2026-08-29. Qualified with limits: catalog,
first-run disclosure, dependency planning, durable installed state, update
visibility, transactional managed-tree execution, and the exact-hash native
Codex lifecycle are implemented. Other component families stay visible but
blocked until their own locks and production drivers are qualified.

## Context

Agent Rocko combines capabilities from TQ, TTS, Omni, ComfyUI, and VME into one
fresh Linux product. Copying donor installers, virtual environments, caches,
model stores, and startup behavior would duplicate dependencies and make an
"install everything" configuration slow even when most capabilities are idle.
The base distro must therefore remain useful and truthful with no optional
model, engine, CLI, trainer, or creator pack installed.

The product also needs a frontend-neutral first-run and maintenance boundary.
It must disclose expensive work before it begins, show unknown facts as
unknown, share compatible dependency groups, preserve the previous qualified
version during replacement, and refuse to execute unqualified catalog rows.

## Decision

`config/product/optional-components.json` is the strict product catalog for
optional capabilities and shared dependency groups. It fixes the normal
runtime to one direct CPython 3.14.7 with no virtual environment by default.
Every component is unselected and dormant by default, declares an install
method, exact or pending target, dependencies, conflicts, shared groups,
compatibility environment, estimates, and qualification state.

`OptionalComponentPlanner` resolves a bounded dependency closure, deduplicates
shared groups, rejects conflicts and unqualified targets, and requires explicit
confirmation for expensive work. Planning executes nothing. The durable
`OptionalComponentStateAuthority` uses revision checks and records installed
versions, shared groups, and the operation that changed state. Update discovery
compares that state with the catalog but performs no automatic update.

`components.read` now exposes capabilities, lean first-run choices, catalog,
state, no-execute plans, and update requirements. The first-run response has a
strict public schema. It reports exact values where AR has them and null/unknown
for size, time, cost, hardware, or licensing facts that have not been proven.
It never selects, downloads, starts, or warms a component.

`components.manage` exposes no-execute planning plus the separately qualified
native lifecycle. Production execution is available only through an injected
qualified manager and a reviewed immutable bundle or release plan. The current
native Codex lock uses a pinned release, exact size and SHA-256, HTTPS
acquisition, staging, verification, atomic publication, operation identity,
rollback, recovery, and app-local ownership. Private cache paths are removed
from remote receipts. Cancellation and deadline checks fail before effects;
component drivers must add deeper cooperative cancellation when they are
qualified.

The generic transaction engine supports staged execution, live verification,
one-revision commit, reverse rollback, restart recovery, bounded journals, and
explicit driver registration. This does not qualify a donor installer or a
catalog row by itself.

## Consequences

- Installing every future pack does not imply starting every worker, reserving
  a GPU, loading weights, or slowing unrelated startup paths.
- Compatible packs may share one dependency group and content-addressed cache;
  an incompatibility exception must be named, justified by reproduced evidence,
  owned by specific engines, and independently removable.
- Update discovery does not mutate credentials, download data, or start an
  expensive build.
- Python/source-build/model/content drivers, range-resumable acquisition,
  complete SBOM/license manifests, reference-counted shared-blob removal,
  repair/disable policy, and most component-specific execution remain later
  qualification gates. They are not represented as complete.

## Excluded alternatives

- Copying donor venvs, installers, startup services, caches, or mutable models.
- Treating every optional component as part of the base image.
- Silently creating a fallback Python environment when a dependency conflicts.
- Executing a pending catalog target because a donor once installed it.
- Reporting an unknown download, build time, license, hardware limit, or cost
  as zero.
