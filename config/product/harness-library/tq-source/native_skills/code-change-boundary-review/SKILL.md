---
name: code-change-boundary-review
description: Inspect a code change for failure boundaries that a green source test suite can miss, and return the fixed TQ boundary assessment matrix with concrete evidence.
---

# Code Change Boundary Review

Use this procedure for one bounded code review. It supplements the task's
acceptance criteria; it does not expand product scope or require broad retesting.

Inspect the changed code and the smallest relevant callers/tests, then return
one `boundary_assessments` row for each domain below. Use `satisfied` when the
applicable risk has direct evidence, `not_applicable` with a concrete reason
when the change cannot touch that boundary, or `unknown` when evidence is
missing. An `unknown` result forbids a pass.

1. `negative_and_default_paths` — invalid, empty, absent, default, cancellation,
   and failure inputs cannot manufacture success. Demo or synthetic evidence is
   opt-in and cannot satisfy a production path.
2. `durable_input_and_restart` — persisted or externally supplied data is
   bounded before buffering, decoded strictly, rejects duplicate/invalid shape,
   and has honest restart, legacy, and partial-write behavior. Inspect every
   sibling lifecycle path for the same durable record family: create/publish,
   read/list, update/reconcile, and delete/unpublish must share the same size,
   regular-file, link, decode, and shape protections. A safe writer paired with
   an unbounded delete-time reader does not satisfy this domain.
3. `installed_artifact` — when packaging, exports, entry points, resources, or
   dependency metadata changed, an isolated built/installed artifact exercises
   the public import/resource path. Source-tree imports alone do not count.
   When the repository supports multiple operating systems and changed code
   calls OS-level filesystem, process, path, or socket APIs, require direct
   evidence on each affected platform or an explicit guarded fallback.
4. `cross_authority_lifecycle` — every registry, lease, reservation, owner, or
   live-reference authority involved in a transition is consulted; at least one
   illegal transition is covered. When an adapter, API, or UI projects typed
   production state, exercise it from the real production type or durable
   checkpoint. A mutable fake or test-only mapping proves only the seam. Verify
   separately that projection-local events cannot mutate authoritative state
   unless the production contract explicitly grants that authority.
5. `transport_resource_bounds` — timeouts, deadlines, size limits, cancellation,
   and concurrency bounds reach the earliest transport/resource boundary.
   Checking size only after an unbounded response was buffered does not count.
6. `runtime_guards` — production invariants use explicit runtime checks rather
   than `assert`; strict static checks or optimized-runtime behavior are covered
   when applicable.

Do not treat a full-suite exit code as proof that these domains were exercised.
Request only the smallest missing deterministic check. Do not invent a defect
when a domain is genuinely not applicable.
