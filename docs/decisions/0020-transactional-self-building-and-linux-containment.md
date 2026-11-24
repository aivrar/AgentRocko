# ADR 0020: Transactional self-building and exact Linux containment

Date: 2026-08-28

Status: accepted and foundation-qualified

## Context

H1-H3 established canonical events, typed execution, one global resource
broker, durable operation and capsule graphs, verified context, and current
implementation knowledge. AR still could not safely turn a diagnosed missing
capability into an isolated candidate, qualify it, replace a running release,
restart exact owned processes, roll back a bad build, resume the original
objective, or prove that whole-distro shutdown removed every child.

The governing rules are **No fancy precarious voodoo code** and **Speed is
King; Quality is God**. Self-building must therefore be an explicit bounded
transaction, not live Python injection, mutable in-place patching, task-text
guessing, a retry maze, or a success claim based on the proposing agent.

## Decision

### Isolated, content-addressed candidate assembly

`SelfBuildWorkspaceAssembler` diagnoses an exact implementation-graph gap,
validates a declared effect/source policy, snapshots a bounded trusted source
tree, and applies an exact file-change contract only inside a candidate root
outside the running source. It rejects symlinks, traversal, undeclared source
scope, excluded runtime/state/secret paths, oversized files, and base-tree
drift. The result is a content-addressed immutable build with a tree manifest,
hashes, provenance, and SBOM.

`load_candidate` reconstructs a candidate from its durable receipt, rejects
symlinked receipt/tree paths, and re-verifies the immutable tree before replay.
The mediated repository surface can now request one exact bounded file action
through this assembler, but only after exact durable approval. It does not
receive qualification or promotion authority.

### H2-scheduled qualification and independent evidence

`SelfBuildQualificationExecutor` admits only dependency-ready checks through
the existing H2 broker. Independent checks in one ready frontier run
concurrently under the qualified ceiling; dependencies remain ordered.
Commands use exact argv, exact executable binding, no shell, bounded output,
bounded time, sanitized environment, exact PID incarnation, durable resource
receipts, and whole-distro containment when present. The sealed candidate is
reverified after every frontier, so a check that mutates it invalidates the
qualification. Completed journals replay only after their native evidence logs
are rehashed.

### Guardian promotion, restart, rollback, and continuation

`SelfBuildPromotionGuardian` requires proposer/evaluator/reviewer/guardian
separation, exact build and qualification identity, all declared checks, an
explicit runtime controller, reversible external-state migrations, and a
checkpoint-bound original operation. `ManagedReleaseDriver` prepares and swaps
same-filesystem trees, retains the exact prior build for rollback, and seals
active release files read-only. Running code is never edited in place.

`ContainedGuardianRuntimeController` owns exact build/runtime state and exact
process incarnations through the distro containment authority. Promotion stops
the prior runtime, activates the candidate, applies idempotent reversible
migrations, starts and checks the candidate, and resumes the original
operation. Failed health stops the bad runtime, reverses applied migrations,
restores the prior build, and starts it again. Every phase is durable and
restart-recoverable; incomplete recovery is visible rather than retried
indefinitely.

### One whole-distro lifecycle authority

`DistroRuntimeComposition` creates one validated distro instance identity, one
structured operation log, one SQLite exact-process registry, one cgroup-v2
leaf, and one idempotent shutdown identity. Embedded TTS/Omni processes,
resource-governed native build checks, and optional Codex/Grok CLI children all
join this same boundary while H2 remains the scheduling authority.

The Linux launcher supports the standard unified cgroup-v2 root and WSL's
hybrid `/sys/fs/cgroup/unified` layout explicitly. It creates one instance
leaf requiring `cgroup.procs` and atomic `cgroup.kill`. Shutdown first invokes
logical participants, then exact PID/start-token ownership, then atomic cgroup
kill, and succeeds only when both the registry and leaf report no survivor.
The external stop script signals only the recorded supervisor PID and invokes
the same `agent-rocko distro shutdown` operation. It does not use `pkill`,
process-name matching, wildcard deletion, or guessed process groups.

## No-voodoo consequences

- Candidate and promotion identifiers are hash-mapped before becoming path
  components; no opaque identifier is interpreted as a path.
- Source, candidate, active release, runtime, receipt, executable, operation,
  and process identities must agree exactly.
- Every loop has a fixed time/count/byte bound. Backpressure with no progress
  is a visible result, not a poll-until-lucky path.
- Process launch uses explicit argv and `shell=False`; Linux cleanup uses exact
  incarnations plus one kernel-owned cgroup leaf.
- The guardian cannot silently invent an unknown prior build, skip runtime
  lifecycle control, accept non-reversible migrations, or treat a failed
  participant as clean shutdown.
- Read-only release trees and external-state migrations prevent mutable
  running-version drift.

## Rejected alternatives

- Edit the installed/running source directly and restart optimistically.
- Let the proposing worker approve or promote its own output.
- Run qualification outside H2 or reserve the same resources twice.
- Use process names, command substrings, negative PID guesses, or `/proc`
  discovery as the packaged shutdown authority.
- Create a second scheduler, Python, venv, public port, or UI-owned lifecycle.
- Retry a dirty promotion or shutdown receipt until it appears successful.
- Claim that a mocked check, downloaded dependency, or started process proves
  the requested feature works.

## Qualification evidence

The integrated CPU-only H4 qualification asks for a deliberately absent
feature, diagnoses the exact gap, assembles a sealed candidate, admits two
independent checks concurrently through H2, independently evaluates/reviews
it, promotes it while stopping and restarting a real contained child process,
checks the requested file and runtime, and resumes the original durable
operation. It then promotes a deliberately bad candidate, observes failed
health, stops it, restores/restarts the prior release, and proves clean
whole-distro shutdown.

The original focused gate reported 90 passed in 20.27 seconds with Ruff clean.
The superseding full gate reports 1,487 passed, 6 expected skips, and 399
subtests, including the mediated candidate and exact-observation containment
regressions. A separate live WSL qualification attached a real child to the hybrid cgroup-v2 leaf,
used atomic `cgroup.kill`, and observed zero survivors. No GPU, local model,
provider credential, new listener, second Python, venv, or UI was used.

Exact commands and source hashes are recorded in
`docs/qualification/2026-08-28-h4-transactional-self-build.json`.

## Honest remaining boundary

H4 is substantially qualified, not the final cross-platform survival system.
A live Codex run now prepared and reloaded one exact-approval isolated
candidate while proving live source unchanged. It did not author qualification
specifications, run independent qualification, or receive guardian promotion
authority. The long-range design still requires multi-file candidate plans, a
complete live provider-authored candidate-to-independent-qualification-to-
guardian-promotion journey, installed whole-product replacement, and the small
compiled Windows guardian with safe mode. Those remain explicit gaps and
prevent a 10/10 H4 claim.

## Superseding qualification: multi-file plan to guardian promotion

The first two gaps in the preceding boundary are now closed for one real
bounded live journey. A provider-authored two-file plan selected reviewed check
IDs and dependencies. An independent compiler revalidated every sealed
identity and translated that selection into host-owned exact executable, argv,
resource, timeout, and dependency specifications. H2 ran two qualification
checks; independent evaluation and review approved the exact outcome; only the
guardian received promotion authority. Three health checks passed, the durable
objective resumed, and runtime shutdown reached zero resource and containment
residue.

The provider could not select an executable/argv/resource envelope, evaluate
or review itself, claim guardian authority, or access a generic shell. These
are structural constraints, not prompt instructions. Live evidence is
`docs/qualification/2026-08-28-mediated-self-build-plan-codex-cli.json`; the
superseding source gate is Ruff clean with 1,496 passed, 6 expected skips, and
399 subtests.

Fresh direct-Python 3.14.7 portable generation
`AgentRocko-0.1.0-20260828-104735` contains this behavior and passed independent
relocation after normal no-UI first-start resource initialization. Its promoted
rootfs SHA-256 is
`4B3E25E311A314F976BD586308EE875C3142B5854CC2CB7E578A944CC5CC5890`.

H4 is now estimated at **94%**, not 10/10. Installed whole-product
self-replacement and the compiled Windows guardian/safe-mode path remain
material H4 boundaries. Broader command/browser/creator execution, recursive
journeys, semantic learning, neutral benchmarks, and donor product integration
remain harness/product boundaries rather than permission to weaken H4's
authority separation.

## Superseded remaining boundary: ADR 0025 native survival

ADR 0025 closes the installed whole-product replacement and compiled Windows
guardian/safe-mode gaps above. The stable guardian is outside the replaceable
runtime and owns exact six-file switching, durable per-file journal, handoff,
health identity, rollback/recovery, bounded restart, and safe mode. Native
fixture and real 1.24 GB old-to-new-to-old envelope qualifications pass without
launching UI or runtime. H4 is now estimated at **98%**, not 100%, because the
stable guardian itself requires a separate independently qualified bootstrap
update and broader production-duration recovery proof remains.
