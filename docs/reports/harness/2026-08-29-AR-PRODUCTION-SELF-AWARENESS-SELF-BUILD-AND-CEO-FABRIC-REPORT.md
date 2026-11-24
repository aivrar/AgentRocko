# Agent Rocko production self-awareness, self-build, and CEO fabric report

> Historical composition checkpoint. Its ordinary-chat and recursive-tool
> limitations were addressed by ADR 0041 and are superseded by
> `docs/reports/harness/2026-08-29-AR-UNIFIED-HARNESS-COMPLETION-REPORT.md`.

Date: 2026-08-29

Status: complete and qualified for the accepted bounded campaign.

## Outcome

Agent Rocko's previously separate H1 harness, H2 global resource broker, H3
durable recursive-agent/operation foundations, implementation/history
authorities, and H4 guarded self-build chain are now composed by the normal
production distro runtime. The composition has one persistent master capsule
named `rocko`, bounded subordinate capsules, one agent graph, one operation
graph family, one service registry, one global resource configuration/broker,
one Python runtime, one public ingress, and one coordinated shutdown owner.

This closes the central defect found in the preceding audit: the features are
no longer merely qualified libraries that the product never instantiated.
They are production application services available to direct callers and,
subject to authentication/scopes/readiness, remote callers through the same AR
ingress.

"Self-aware" here means operationally aware of the product's own declared and
observed build, implementation, capabilities, dependencies, durable capsule
and operation state, history/evidence, qualification state, and promotion
boundary. It does not mean consciousness.

## Production CEO/master and sub-orchestrator fabric

- `OrchestratorFabric` creates and durably reconciles the single master
  capsule `rocko`. A changed process/runtime instance does not create a new
  master identity.
- Sub-orchestrators are durable capsules with explicit parent, role, skill,
  provider, visibility, concurrency, and delegated-authority boundaries.
  Cross-subtree operation authority is rejected.
- Team, goal, schedule, visibility-grant, mailbox, and direct-message state is
  durable and command/idempotency fenced. These are product-domain records;
  this work did not create or use a Codex persistent goal.
- Due schedule dispatch is crash safe and writes bounded capsule assignments.
  It is invoked explicitly by the production API/startup path; there is no
  second scheduler or hidden polling thread.
- Recursive operations use the existing H3 DAG/supervisor, route every
  workload through its exact capsule authority, and acquire/release through
  the one H2 broker. Reviewer work is independently routed.
- Restart reconciliation terminalizes stale unbound H2 work instead of
  silently adopting ambiguous ownership.
- Capsule chat uses the existing H1 model harness. The capsule's exact role,
  skills, provider policy, authority, parent, and purpose are now inserted into
  the actual provider system message. The routing receipt hashes the same
  binding, and replay after restart does not execute the model twice.

## Self-awareness and history

- `implementation.read` exposes the implementation/capability graph and its
  exact source mappings. The mappings now cover the production application
  services as well as contracts, graph authorities, supervisor, scheduler,
  self-build chain, qualification runner, and guardian boundary.
- `history.read` exposes bounded historical recall over the durable history
  authority and production events.
- `orchestrators.read` exposes master/capsule, team, goal, schedule, mailbox,
  operation, and reconciled fabric state without exposing private model
  conversation content to unrelated capsules.
- The reconciled self-model distinguishes declarations, live observations,
  retained artifacts, qualification evidence, and guardian ownership rather
  than guessing that newest means installed.
- The product manifest now truthfully declares `qualified` packaging and
  dependency state for the direct CPython 3.14.7 foundation. The former stale
  `preassembly`/`required` declarations were corrected.

## Guarded self-building

- `self_build.manage` supports bounded assessment recording, proposal,
  explicit approval, sealed candidate preparation, independent qualification,
  independent review, status, candidate inspection, and promotion-readiness
  projection.
- Candidate preparation binds the approved assessment, source fingerprint,
  dependency lock, change set, reviewer evidence, and H2 lease. Replays after
  restart return the durable result.
- Static Python qualification compiles candidate Python under
  `src/agent_rocko`, `packaging`, and `engines`; it does not import candidate
  code into the live product process. Product qualification checks the bounded
  declared product surface.
- Failed preparation records an exact failed terminal release reason; a
  successful preparation records an exact completed reason.
- Review evidence is canonicalized, sorted, and deduplicated before binding.
- The production Python process cannot replace its own installed product.
  Promotion and rollback remain the native Windows guardian's authority. The
  self-build service reports readiness for that separate transaction but does
  not smuggle promotion into Python.

## Existing unified product rules preserved

- one direct AR-owned CPython 3.14.7; no default venv;
- one authenticated public ingress at `127.0.0.1:10190`;
- one application-service registry and generated OpenAPI/manifest;
- one global H2 resource broker/configuration;
- one artifact authority and one coordinated shutdown path;
- lean, opt-in heavy components; no model/GPU work in this campaign;
- no donor runtime or VME Windows build use;
- no visual UI work.

The service catalog now contains 38 capabilities. Generated OpenAPI and the
hashed API manifest were regenerated from that catalog after the new
orchestrator, implementation, history, chat, and self-build bindings were
added.

## Important honest boundaries

- Ordinary capsule chat is authority-aware and durable, but it does not yet
  autonomously translate arbitrary natural language into mediated tool calls
  or a self-build transaction. Authenticated callers use explicit typed
  service actions. A future tool-call composition must remain bounded,
  reviewable, and approval gated.
- Recursive H3 operation work is bound to H1 routing and H2 resources. The
  separately qualified general mediated-tool turn runner is not yet a default
  step inside every recursive workload.
- Schedules enqueue durable assignments; they do not create a hidden resident
  executor or automatically interpret an assignment as arbitrary code.
- Native guardian promotion/recovery remains a separate installed-product
  transaction and is not claimed merely because a source candidate passed
  qualification/review.
- Physical per-capsule process/container isolation, high-scale semantic
  memory, live Codex/Grok end-to-end journeys, GPU/model journeys,
  long-duration soak, and neutral competitor benchmarks remain later evidence
  gates.
- This is close-to-10/10 for the accepted local production-composition scope,
  not a 10/10 claim for the complete future Agent Rocko product or competitor
  superiority.

## Verification

Source implementation checks completed before the final release gate:

- 163 focused production-composition tests passed after three defects found by
  the first broad focused run were repaired.
- The first full run reached 1,716 passed, 6 skipped, and 399 passed subtests
  with only two stale generated-contract failures. Regenerating OpenAPI and
  the API manifest repaired both; the final full run then passed 1,718 tests,
  6 skips, and 399 subtests in 446.24 seconds.
- Model harness/routing/recursive coverage passed 30 tests after the capsule
  system-context delivery correction.
- Static candidate Python qualification passed 234 files totaling 5,299,588
  bytes.
- Maintained changed product files pass Ruff. The whole-repository Ruff audit
  continues to report only the 43 already-known E402 findings in transplanted
  TTS engine modules; they were not rewritten as part of this campaign.

The exact changed production source/test Ruff scope passes.

The fresh optimized portable generation is
`build/portable/AgentRocko-0.1.0-20260829-061857`. Its 1,248,235,520-byte
rootfs has SHA-256
`F983749C52B601632D3DDEE0B2425A53D0EFAC30AC00007A69756E8CD06A2789`.
The build used CPython's official PGO workload, which passed all 43 files
(9,910 tests run and 273 skipped), and the installed runtime reverified all
114 expected modules with zero missing or failed imports. The resulting distro
has direct CPython 3.14.7, no venv, the exact qualified lean dependencies, and
no build toolchain.

Independent relocated qualification passes. It verifies the exact archive
hash/size, installed Python and product path, native modules, installed
contracts/config, build-package removal, first-start H2 configuration, empty
broker, qualified native component review plan, and installed product doctor.
The two failed invocation records immediately before it are retained: one for
omitting `PYTHONNOUSERSITE=1`, and one for omitting the explicit first-start
resource-config step. Neither failure ran AR or found an artifact defect.

Independent fresh-rootfs qualification passes in 26.203 seconds. It proves two
real starts, persistent native credentials/state, 38 discovered capabilities,
38 generated OpenAPI paths, authenticated API access, typed queries,
contracts, observability/resources, 16 concurrent health requests, SSE,
resumed SHA-256-verified artifact ranges, VME persistence and conflict
handling, native plus legacy shutdown, idempotent stop, no open checked port,
and no owned process survivor.

Evidence:

- `docs/qualification/2026-08-29-production-self-aware-final-relocated-portable.json`;
- `docs/qualification/2026-08-29-production-self-aware-final-fresh-portable.json`;
- `docs/qualification/2026-08-29-production-self-aware-failed-relocated-user-site.json`;
- `docs/qualification/2026-08-29-production-self-aware-failed-relocated-missing-first-start-config.json`.

No temporary build or qualification WSL distro remains registered. The host
safety guard declined to delete the two already-empty qualification import
directories under `build/qualification-work`; they contain no rootfs or data.

## Continuation boundary

This campaign ends at the qualified boundary above. The next work must be
chosen with the user. Do not begin visual UI work without first telling the
user and discussing how the unified application and the six unimplemented TQ
dashboard concepts should be brought together.
