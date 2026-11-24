# Agent Rocko current codebase and plan-alignment audit

Date: 2026-08-27

## Audit question

Does the current Agent Rocko codebase look technically healthy, was it being
built according to the planning files, and is its trajectory correct for the
now-clarified final product?

## Executive judgment

The current codebase is not a failed build and should not be discarded. It has
a substantial, carefully tested foundation for identity, state authority,
bounded persistence, restart reconstruction, connection projections, resource
contracts, shared-ingress routing, and one exact-instance TTS workflow family.
The maintained tests and static checks are genuinely green.

However, the build is not ready to continue blindly. It followed the original
F0 and accepted-ADR program closely, but several transitional F0 assumptions
became executable constraints in the contract spine, registry, schemas, and
tests. Planning files accumulated conflicting stages without marking older
statements as superseded. At the same time, work advanced deeply into
transport-injected TTS composition before deterministic supervision, resource
observation, the real Agent Rocko harness, the unified ingress server, or one
public end-to-end UI/CLI operation path became operational.

The concise verdict is:

> The build started in a technically disciplined direction, but plan governance
> and implementation sequencing drifted. Preserve the strong foundation,
> correct the donor-era assumptions and public composition gaps now, and do not
> add another broad capability slice until those corrections are qualified.

This audit found no reason to rewrite the whole repository. It did find issues
that become much more expensive if additional checkpoints, clients, adapters,
or persisted user data are built on them.

## Scope and method

This was a non-corrective audit. No production code or tests were changed.
The review covered:

- The dirty working tree and sole Git baseline.
- All Python modules under `src/agent_rocko`, the public package shim, package
  metadata, JSON contracts, foundation configuration, tests, and accepted ADRs.
- The current bootstrap, README, mentor build plan, design concepts, creator
  inventories, and newer user directives, with older statements classified as
  historical or transitional where appropriate.
- Production-path structure, package exports, persistence boundaries, public
  CLI/UI composition, service identities, transport availability, and the
  difference between deterministic contract tests and real operational proof.
- Full tests, lint, compilation, diff integrity, foundation validation, import
  behavior, dependency health, and wheel contents.

The four donor distros and the separate VME Windows build were not opened,
started, or modified. This audit judges the AR repository and its recorded
evidence; it is not a fresh live qualification of donor behavior.

## Verified repository state

At audit time:

- Git had one commit: `21029d8 Establish initial local baseline`.
- Nearly all meaningful AR implementation, tests, ADRs 0002-0009, and current
  planning updates existed only in the dirty working tree. Many files were
  untracked.
- The source contained 84 Python files and approximately 27,970 lines.
- The test tree contained 95 Python files and approximately 23,863 lines.
- There were 43 contract files and 9 ADRs.
- TTS-named production modules accounted for approximately 6,210 source lines;
  TTS-named tests accounted for approximately 8,320 lines.
- The project remained a dependency-light Python wheel foundation. The package
  declared Python `>=3.10`, no runtime dependencies, and no distro lockfile,
  Linux image/build recipe, service unit, installer, or canonical dependency
  manifest.

Verification results:

| Check | Result |
| --- | --- |
| Full pytest | 1,032 passed, 1 skipped in 38.65 seconds |
| Skip reason | Symlinks unavailable in one artifact-delivery test |
| Ruff | Passed |
| `compileall` | Passed |
| `git diff --check` | Passed; line-ending warnings only |
| Foundation registry CLI validation | Passed against the current F0 schema |
| `pip check` | No broken requirements |
| Public import | Resolved to the canonical `src/agent_rocko` package |
| Wheel build | Passed; 90 entries |
| JSON contract schemas in wheel | 0 |
| Foundation registry in wheel | 1 |

The green suite is valuable evidence for the behaviors it exercises. It is not
evidence that Agent Rocko can yet operate as an assistant, launch or recover a
service, observe hardware, serve the unified API, call the real TTS service, or
run inside the final Linux distro.

## Planning-file lineage and current authority

### What remained reliable

- ADRs 0002-0009 accurately describe the transport-neutral contracts and
  compositions that are present in the source.
- `START-HERE-FULL-BUILD.md` accurately records the current test baseline and
  is candid that shared ingress is not yet socket proxying, authentication, or
  service launch.
- The later parts of `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` contain the correct
  ground-up consolidation principle: one canonical Python is the rule,
  compatibility runtimes are limited exceptions, and the donor applications
  are migration inputs rather than permanent packaging constraints.
- The mentor plan correctly says that current source and tests outrank dated
  reports and that one real vertical slice, supervision, resource control, and
  harness behavior are required.

### What became stale or ambiguous

- Early design sections say the applications should retain isolated runtimes
  and separate virtual environments. A later section revises that direction,
  but the earlier text was never marked superseded.
- The mentor plan and the fresh bootstrap still include language saying not to
  force one Python or merge venvs. That conflicts with the current user
  directive that one AR-owned distro Python is the default and isolation must
  be a proven exception.
- ADR 0001 and `docs/foundation/preservation-boundaries.md` are explicitly F0
  transition documents, but remain approved/active-looking and are enforced by
  current code and tests.
- `README.md`, `03-video-maker-editor.md`, `docs/research/design/DEEP-DIVE-ASSESSMENT.md`, the shared
  dependency inventory, and the foundation registry treat the native Windows
  VME product as authoritative. The current directive says to ignore it and use
  the VME distro.
- No maintained inventory currently describes the user-designated VME distro
  as the authoritative donor. The only detailed VME inventory in this
  repository describes the Windows build and labels the WSL distro as legacy.

The current `CURRENT-USER-DIRECTIVES.md` resolves the authority conflict for a
human reader, but the production configuration, schemas, and tests have not
yet been reconciled to it.

## Build-sequence alignment

| Planned area | Current state | Audit judgment |
| --- | --- | --- |
| Repository bootstrap | Source layout, package, tests, documents, contracts, and CLI exist | Strong foundation, but recovery history is weak because almost all work is uncommitted |
| Contract spine | Extensive typed identities and schemas exist | Strong implementation, but donor-only service IDs are a pervasive design error for AR itself |
| Deterministic supervision | Pure transition and recovery authority exists | Contract work only; no process control, guardian, candidate version activation, readiness probe, or rollback executor |
| Resource authority | Budgets, observations, reservations, assessments, and leases exist | Contract work only; no CPU/RAM/GPU/process/I/O observer, broker, interactive reserve enforcement, or cleanup executor |
| TQ harness core | Conversation/work/evidence/review/steering/cancellation authorities exist | Useful semantics, but no actual agent harness, provider/model execution, tools, browser/research/coding loop, or worker launcher |
| Restartable vertical slice | `RepositoryVerticalSliceOperation` composes state and restart reconstruction | Backend composition is substantial, but the public operation CLI uses a different checkpoint and no real worker |
| Shared ingress | Stable endpoint, listener authority, discovery, exact routing, and durable checkpoint exist | Strong routing foundation, but no HTTP/WebSocket server, auth, TLS, streaming proxy, or unified public port exists yet |
| Donor integration | TTS contracts and exact-instance workflow family are extensive | No concrete production HTTP transport or live donor qualification; Omni and VME adapters are absent |
| Unified UI | Small loopback status/event projection exists | Foundation demonstration only; no chat, Canvas, media library, operations UI, or shared-ingress hosting |
| Linux distribution and dependencies | Python wheel only | The canonical Python, unified dependency graph, Linux distro assembly, update, and pack system have not started |

The original numbered mentor sequence placed operational supervision, resource
authority, and the TQ harness before application integration. Pure contracts
for supervision and resources were added, but operational work did not follow.
The implementation then moved into many TTS lifecycle, checkpoint, delivery,
verification, review, and completion layers. That work is not inherently
wrong, but its depth is disproportionate to the absence of a real AR execution
path.

## Findings

### High 1: the identity spine cannot represent Agent Rocko

`src/agent_rocko/contract_spine/identity.py` defines allowed service IDs as
exactly `tq`, `omni`, `tts`, and `video_maker`. Twenty-six JSON spine schemas
repeat that closed enum, and the foundation registry adds two Python files that
hard-code the same donor set. The public runner defaults its session identity
to `service_id="tq"`, and verification defaults to TQ as well.

The tests explicitly require the F0 four-service tuple. Consequently:

- Agent Rocko cannot identify its own service, sessions, operations, events,
  receipts, capsules, endpoints, checkpoints, or artifacts as Agent Rocko.
- The new control plane is implicitly masquerading as TQ.
- Optional capability packs, future service families, and qualified extensions
  cannot acquire a new service identity without changing version-1 schemas and
  many tests.
- Additional persisted data would increase the later schema-migration cost.

This was aligned with the original F0 donor-suite registry, but it is not
aligned with the fresh unified Agent Rocko product. The identity model must be
settled before more public contracts or durable records depend on it.

### High 2: the installed foundation registry and its tests enforce obsolete F0 topology

The only packaged configuration describes four preserved donor runtimes,
preferred donor ports, typed adapters, and `preserve_runtime`. Its VME entry is
`native-windows-portable-service`. The Python validator requires exactly this
shape, and tests deliberately reject any other integration or isolation
policy.

This is more than stale prose: `agent-rocko foundation validate` validates the
obsolete topology, and the wheel installs it. A fully green suite therefore
currently confirms an architecture that conflicts with the latest directives.

The useful donor inventory should be retained as migration evidence, but it
must not continue to masquerade as the final AR service registry or default
product topology.

### High 3: the public operation CLI and served UI do not form one vertical slice

The public `operation run` and `operation resume` commands use
`SingleAssignmentOperation`, whose checkpoint is a serialized
`FrozenWorkPath`. The public `ui serve` command always reconstructs a
`RepositoryVerticalSliceOperation`, whose checkpoint requires `path`,
`workspace`, `worker`, `mailbox`, `connection`, and `artifacts`.

The audit created a valid completed CLI operation checkpoint and passed it to
the served-UI checkpoint loader. Reconstruction failed with the two checkpoint
families' missing and unexpected fields. No maintained test composes the public
operation CLI checkpoint into the public UI.

In addition, the CLI has no way to supply real worker evidence or a real
verification observation. Without `--allow-synthetic-demo`, its runner stops
because external evidence is required. With that switch it can demonstrate the
state machine, but it is explicitly synthetic.

Therefore, the planned public path from operation through UI display and
restart is not complete. The newer repository vertical slice is the stronger
composition, but it has not replaced or been connected to the older CLI path.

### High 4: supervision authority state is externally mutable and permissively decoded

`SupervisionAuthorityState` calls itself "immutable-ish", stores mutable public
dictionaries, and asks callers not to mutate them. Its `to_dict()` method
returns the internal `targets` and `readiness_map` dictionaries directly.

The audit mutated a mapping returned by `to_dict()` and observed the original
authority state change. This violates the project's singular-authority and
immutable-state doctrine. Rejection envelopes that expose `state.to_dict()`
can also leak a mutation path to the supplied authority state.

Its public `from_dict()` accepts missing fields through `.get()` and silently
constructs defaults. The more careful recovery function validates its input,
but the exported general reconstruction API does not. This early authority
implementation is weaker than later frozen/mapping-proxy authorities and needs
to meet the same standard before an OS supervisor depends on it.

### High 5: the implementation has no durable Git milestone after the initial baseline

The full current build is concentrated in a dirty tree above one initial
commit. This prevents normal history-based review, bisecting, clean release
construction, and simple recovery to known intermediate states. The dirty tree
must be preserved; it must not be reset or cleaned. Nevertheless, it is a major
continuity risk for a self-updating and recovery-oriented product.

A verified snapshot or appropriately reviewed commit sequence is needed before
large corrective work, but creating it is a separate authorized action and was
not performed by this audit.

### High 6: green tests primarily prove contracts, not the working product

The TTS adapters accept injected transport protocols. There is no concrete GET,
POST, or bounded binary HTTP transport implementation in the source. TTS tests
use fakes, mocks, lambdas, and injected boundaries. This is valid for contract
qualification but does not prove the real TTS distro contract still matches or
that synthesis works through AR.

Similarly:

- Shared ingress does not bind a socket or proxy HTTP/WebSocket traffic.
- Supervision performs no OS process control.
- Resource assessment receives observations from its caller and probes no
  hardware.
- No model provider, TQ harness, worker process, tool executor, browser,
  research, or coding runtime is present.
- The served UI is a separate loopback HTTP projection rather than a route on
  the unified ingress.

The documentation is generally honest about these deferred pieces, but the
size of the test suite and use of phrases such as "vertical slice" can obscure
how little real execution has been qualified.

### High 7: implementation effort became TTS-heavy before core runtime proof

The exact-instance TTS work is careful and reusable. It preserves identities,
distinguishes routing and transport errors, bounds artifact bytes, checkpoints
restart intent, protects delivery, and separates verification, independent
review, and completion.

The sequencing problem is that approximately 6,210 production lines and 8,320
test lines now belong to TTS-named paths while there is still no concrete TTS
transport, no real agent harness, no operational supervision/resource path,
and no unified ingress server. Several consecutive layers prove that injected
functions call other injected functions exactly once. Those layers reduce
semantic risk, but they do not yet reduce the highest product risk: whether one
real Agent Rocko operation can run, recover, and present itself coherently.

No additional broad TTS lifecycle layer should precede one real core path.

### High 8: Linux, canonical Python, dependency convergence, and the VME distro are not yet grounded

The repository currently declares a broad Python `>=3.10` range and no runtime
dependencies. There is no exact canonical Python decision in executable
configuration, no combined dependency constraint/lock, no Linux distro recipe,
and no pack build or qualification manifest.

This means the existing foundation has not yet created dependency conflicts,
which is good, but it also means the central TTS/Omni sharing question has not
been tested. The current dependency inventories were written around the old
multi-environment design and the VME Windows build. A correct dependency audit
needs the actual VME distro source and the current TTS/Omni engine graphs.

### Medium 1: public JSON schemas are absent from the wheel

The repository has 43 JSON contract files, and tests compare many of them to
Python behavior. The built wheel contains no `*.schema.json` files. It packages
only the obsolete F0 registry as data.

If schemas are part of public discovery, client generation, or offline
validation, installed consumers cannot retrieve the canonical files. Either
the schemas must become packaged product assets or the architecture must define
another authoritative schema-publication path.

### Medium 2: the served UI is an unauthenticated, separate mutation surface

The loopback UI has a POST `/api/update` route that can advance its in-memory
projection. It does not mutate the repository checkpoint, which is a good
authority boundary, but it is unauthenticated and separate from shared ingress.
Another local process able to construct a matching connection event could make
the displayed projection misleading.

This is acceptable only as a clearly bounded foundation demonstration. It must
not become the production UI transport. Production UI events should arrive
through the authenticated unified ingress and its authoritative session/event
route.

### Medium 3: there is no current Linux verification lane

The full suite passed on Windows with Python 3.13.11. No CI configuration or
Linux test lane exists in the repository. The final product is a Linux distro,
and durability code contains platform-specific directory-sync behavior. Before
calling the foundation portable, the same wheel, persistence, locking,
symlink/path, socket, and restart tests need qualification in the target Linux
environment.

### Medium 4: module concentration is becoming a maintenance risk

The public `src/agent_rocko/__init__.py` is about 1,172 lines of exports. The TTS
adapter is about 1,407 lines, resource contracts about 1,047, the work path
about 1,016, and the repository vertical slice about 918. Several functions
exceed 120 lines.

Large files are not automatically wrong, and Ruff passes, but continued
feature growth will make authority boundaries harder to review. Decomposition
should follow actual ownership boundaries after the architectural corrections,
not be performed as cosmetic churn.

## What is strong and should be retained

The audit found substantial work worth carrying forward:

- Explicit service/build/instance/session/operation/job/artifact identities.
- Strict, bounded JSON readers and many fail-closed codecs.
- Replace-based checkpoint writes and recovery-aware state transitions.
- Generation-aware connection snapshots/events with stale-state removal.
- Bounded control workspaces, retained-agent handles, typed mailboxes, and
  candidate qualification gates.
- Clear separation among worker ownership, evidence, verification, independent
  review, receipts, and completion.
- Resource budget/reservation/lease semantics that can accept real observers
  later.
- Stable-ingress listener leases, readiness revalidation, deterministic
  routing, generation floors, and restart reconciliation.
- Exact-instance TTS routing and carefully bounded artifact behavior.
- A large negative-path test suite, installed-wheel export tests, and honest
  deferred-work statements in the later ADRs.

These are strong internal foundations even when all capabilities ultimately
share one distro Python. Typed boundaries and separate authority do not require
separate donor applications or venvs.

## Recommended correction order

This is an audit recommendation, not authorization to implement it.

1. Freeze broad feature expansion and establish a reviewed recovery point for
   the current dirty implementation without losing any existing work.
2. Produce one final-scope specification that marks every old statement as
   final, transitional, historical, or superseded. Update ADR status rather
   than relying only on a precedence note.
3. Decide the canonical Agent Rocko service/capsule identity model and migrate
   the closed donor-only schema before more durable/public data exists.
4. Replace the packaged F0 registry with a distinction between historical donor
   inventory and the real AR product/capability registry. Remove the VME
   Windows product from active AR configuration.
5. Repair supervision state immutability and strict reconstruction, then apply
   the later authority quality standard to any other early F0 classes.
6. Make one real public vertical slice use one checkpoint and one semantic
   state path through CLI/runtime/UI. Eliminate the incompatible public
   operation/UI checkpoint split.
7. Connect a minimal real TQ-derived AR harness path, concrete transport, and
   unified ingress route. Prove actual execution, streaming/progress,
   cancellation, restart, and UI reconstruction before adding more adapter
   breadth.
8. Add real process supervision and one observed resource-admission path with
   interactive reserve and cleanup attribution.
9. Select the exact canonical Linux Python, re-inventory the authoritative VME
   distro, reconcile TTS/Omni dependencies, and create a reproducible Linux
   build and test lane. Add exception environments only for conflicts proven by
   qualification.
10. Resume capability migration one end-to-end slice at a time: TQ core, TTS,
    Omni, then VME workflows, always through the single AR ingress and shared
    product state.

## Final answer to the audit question

Yes, much of the code was built directly from the planning files. The contract
spine, authorities, restart behavior, TTS exact-instance logic, and tests track
the F0 plans and ADRs closely.

No, the trajectory was not fully correct for the entire final product. The
planning trail contained contradictions, and the build overfit the temporary
four-donor F0 topology. It also built a large amount of deterministic
composition before proving one actual Agent Rocko runtime path.

The correct response is a controlled architectural correction, not a rewrite.
The strongest current code can remain, but the donor-only identity model,
obsolete packaged registry, mutable supervision state, public checkpoint split,
and lack of real execution proof should be treated as gates before the full AR
build continues.
