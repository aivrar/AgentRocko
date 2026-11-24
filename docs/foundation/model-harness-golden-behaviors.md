# Model harness golden behaviors and benchmark gate

Status: active foundation contract

Owners: ADR 0016 through ADR 0022

This is the small reproducible H0/H1 behavior corpus for AR's first canonical
model-harness composition. It converts the applicable TQ failure lessons into
AR-owned production-path checks without treating TQ implementation details as
the target architecture.

## Golden behaviors

| ID | Required behavior | Executable evidence |
| --- | --- | --- |
| HGB-001 | Ordinary chat and durable work use the same canonical event store and context projector. | `test_model_harness_runtime.py` chat and repository-analysis cases |
| HGB-002 | A repeated completed request replays its receipt without another provider call; changing the input under the same identity is rejected. | chat replay/conflict and operation replay/scope-conflict cases |
| HGB-003 | A new durable operation cannot begin without explicit Start authority. | explicit-start case |
| HGB-004 | Repository inspection is bounded and read-only; inspection and model output become verified content-addressed artifacts. | artifact and successful repository-analysis cases |
| HGB-005 | Evidence, actual hash verification, independent exact-bound review, and approved completion occur in that order. A rejection cannot complete. | approved and rejected review cases |
| HGB-006 | A worker or reviewer start without a terminal receipt is indeterminate after restart and is never automatically replayed. | worker/reviewer simulated-death cases |
| HGB-007 | Pause interrupts work or review and resumes as a new attempt; cancel stops durably and rejects continuation/late results. | pause, review-pause, cancel cases |
| HGB-008 | Steering durably records the instruction, interrupts active execution, reprojects context, and reruns work. A rejected inactive operation can also be steered and resumed. | active and post-review steering cases |
| HGB-009 | One stream has at most one executor across runtime/store instances. Different idempotency inputs cannot race into duplicate provider dispatch. | execution-lease store and cross-runtime cases |
| HGB-010 | Runtime shutdown rejects new work and signals all active provider exchanges before distro cleanup. | runtime-shutdown case |
| HGB-011 | Local-only routes are loopback at configuration and after hostname resolution; remote plaintext HTTP, inline URL credentials, duplicate JSON, redirects/tool calls by implication, truncation, and oversize fail closed. | provider adapter negative cases |
| HGB-012 | Streaming reaches the existing shared ingress as SSE; repository root is server-fixed; chat, operation, steer, pause, and cancel create no second public port. | served-ingress harness cases |
| HGB-013 | Every canonical command has a correlated secret-safe structural diagnostic record, while protected content remains in the hash-linked canonical authority. | debug-log correlation/redaction and event-integrity cases |
| HGB-014 | Published event and normalized model-result JSON Schemas accept runtime output and reject unsupported shapes through strict constructors/readers. | harness contract-schema cases |
| HGB-015 | The unpatched production composition runs real local HTTP/SSE worker and reviewer adapters through the shared ingress, commits the durable operation, reconstructs a new runtime, and replays without another upstream call. | `test_model_harness_live_composition.py` |

## System, role, skill, and native-CLI routing gate

ADR 0017 implements the first canonical routing authority. The following
behaviors now have deterministic source evidence; credential-backed evidence
is tracked separately so unavailable authentication cannot become a synthetic
pass:

| ID | Required behavior | Required executable evidence |
| --- | --- | --- |
| HGB-016 | Every dispatch binds an immutable core-system policy plus the exact versioned role supplement and authority envelope. A worker, reviewer, verifier, or orchestrator cannot silently assume another role. | `test_harness_routing.py` and routed runtime cases |
| HGB-017 | The initial model context exposes only bounded qualified-skill metadata. Full instructions and callable contracts are loaded only for selected skills, with exact versions and content hashes. | progressive-disclosure and exact-prompt cases in `test_harness_routing.py` |
| HGB-018 | Missing, disabled, incompatible, unqualified, or unauthorized skills fail closed before provider dispatch. A skill cannot expand the role's authority or load undeclared dependencies. | routing-policy negative cases |
| HGB-019 | The canonical route receipt identifies the system policy, role, authorities, skills, worker/reviewer route, provider/model, and projected-context receipt that governed the attempt. Restart and replay preserve that attribution without silently rerouting completed work. | policy-bound chat, operation, integrity, and changed-policy restart cases |
| HGB-020 | Cancellation, failure, steering, and concurrent operations remain isolated when roles or selected skills differ; independent review cannot inherit worker-only instructions, skills, or authority. | existing interruption cases plus concurrent routed chat/operation and reviewer-isolation cases |
| HGB-021 | Optional Codex and Grok CLI adapters can qualify the same provider-neutral routing contract when installed and authenticated, while deterministic doubles cover it without credentials, network, local models, or GPUs. | `test_native_cli_provider.py`; native Codex/Grok role qualification plus native ordinary-chat evidence dated 2026-09-04 |

## Global resource and scheduling gate

ADR 0018 makes resource ownership part of canonical harness correctness:

| ID | Required behavior | Required executable evidence |
| --- | --- | --- |
| HGB-022 | A complete CPU/RAM/GPU/VRAM/I/O/network/process/provider/workspace vector admits atomically against one durable budget and configuration hash; partial admission is impossible. | global broker, schema, configuration, and concurrent broker-instance cases |
| HGB-023 | Interactive/recovery reserve cannot be consumed by batch work, while equal-priority ready work remains fair across operations and favors the explicit critical path. | broker reserve and ready-frontier scheduler cases |
| HGB-024 | Every external process is bound by PID plus start token and every non-process call by an activity identity; expiry retains capacity until cleanup and stale results cannot commit. | process/activity recovery and resource-governed model/native-process cases |
| HGB-025 | Provider token and cost reservations are durable and atomic with machine admission; observed usage settles idempotently and missing usage remains conservatively reserved. | concurrent provider-quota and model-runtime settlement cases |
| HGB-026 | Cooperative preemption selects only the minimum eligible lower-priority batch prefix, is revision/fencing bound, and routes cancellation through the owner. It never force-kills or bypasses provider quota. | global resource preemption cases |
| HGB-027 | Native work uses explicit argv with `shell=False`, a minimal environment, bounded output/logging, exact process-tree cleanup, and visible cancel/timeout/overflow outcomes. | real subprocess cases in `test_resource_governed_native_process.py` |
| HGB-028 | Resource observation uses consistent common OS counters and fails closed on reset; GPU observation is optional and explicit rather than fabricated. | system resource observer cases |
| HGB-029 | Concurrency recommendation requires cold and warm accepted-result evidence; adaptation can reduce but never exceed the qualified ceiling. | resource concurrency tuning cases and H2 qualification evidence |
| HGB-030 | Exclusive workspace identities prevent two mutating owners from admitting concurrently and become eligible for cooperative preemption only under explicit policy. | exclusive-workspace broker and preemption cases |
| HGB-031 | TTS and model lifecycles retain their global lease across the full externally active boundary and release it at a verified terminal/cleanup boundary. | TTS global lifecycle and model resource-governed execution cases |

## Durable recursive agent, context, and knowledge gate

ADR 0019 makes retained agents, long-running operation graphs, verified context,
and searchable self-awareness part of canonical harness correctness:

| ID | Required behavior | Required executable evidence |
| --- | --- | --- |
| HGB-032 | One event-backed capsule graph reconstructs exact master/sub/worker/reviewer/verifier identities, parents, revisions, states, and mailboxes after restart. | durable agent graph reconstruction and integrated H3 qualification |
| HGB-033 | Private child discovery, content, and messaging fail closed until an exact active visibility grant permits the requested scope. Revocation stops later access. | visibility/message negative, grant, and revocation cases |
| HGB-034 | Teams, goals, and once/interval schedules create, transition, update, disable, and reconstruct through complete typed CAS records. | team/goal/schedule update and restart case |
| HGB-035 | Passivation requires a checkpoint and proof that the exact capsule owns no active H2 resource lease; wake continues the same durable identity. | passivation blocked/release/passivate/wake cases and integrated qualification |
| HGB-036 | The durable operation DAG stores an immutable graph artifact, admits only the dependency-ready H2 frontier, fences attempts/leases, propagates dependency failure, and cannot complete without declared acceptance. | durable operation graph and schema cases |
| HGB-037 | H2 preemption cancellation travels durably through the exact owner mailbox and applies only to the matching operation/workload/lease/fencing token, with restart-safe delivery and acknowledgement. | agent operation control router cases |
| HGB-038 | Context compaction preserves exact required middle constraints and call/result groups, records every omission, labels summaries non-authoritative, and leaves canonical history unchanged. | context checkpoint adversarial compaction cases |
| HGB-039 | Checkpoint commit, restore, fork, and handoff verify immutable artifacts, canonical source ranges/hashes, and exact `read_content` authority. | checkpoint tamper, grant, handoff, projector-tail, and integrated restart cases |
| HGB-040 | Workspace and capability awareness is bounded, incremental, secret/symlink safe, AST-backed, generation-paged, hash checked, and tied to files/routes/tools/dependencies/tests/permissions/evidence. | implementation graph and published-contract cases |
| HGB-041 | Historical search indexes only declared event payload paths, filters by both capsule and stream authority, and exact recall rechecks the canonical event and receipt. Private capsule content never leaks. | historical archive isolation, tamper, cursor, and restart cases |
| HGB-042 | Headless callers use a bounded bytes-in/bytes-out API with explicit dispatch and exact method/capsule/operation/stream/control scopes. The boundary creates no port, process, or second authority. | headless API/SDK scope, strict JSON, schema, and operation-control cases |
| HGB-043 | A detached operation survives child checkpoint/passivation and fresh authority reconstruction, restores exact context, wakes/steers/reattaches, passes independent acceptance, and closes with zero active lease/process binding. | `test_h3_harness_qualification.py` |

## Transactional self-build and containment gate

ADR 0020 makes isolated candidate construction, independent promotion, and
whole-distro process ownership part of canonical harness correctness:

| ID | Required behavior | Required executable evidence |
| --- | --- | --- |
| HGB-044 | Gap diagnosis and file changes bind to an exact trusted base, declared source/effect policy, bounded candidate root, and content-addressed immutable build/SBOM. Trusted dirty source remains unchanged. | self-build workspace conflict, traversal, exclusion, zero-byte, and integrated H4 cases |
| HGB-045 | Candidate checks consume the H2 ready frontier, run independent admitted work concurrently, never double-reserve, bind exact native process/log evidence, reject dependency failure/backpressure without spinning, and reverify the sealed tree after every frontier. | self-build qualification and native-process cases |
| HGB-046 | Proposer, evaluator, reviewer, and guardian are distinct; promotion requires exact qualified build/check identity, mandatory runtime stop/start, bounded health, reversible external-state migrations, and checkpoint-bound objective resume. | guardian independence, migration, recovery, and integrated H4 cases |
| HGB-047 | Active releases are same-filesystem swapped, content verified, and read-only. A failed candidate is stopped, the exact prior release is restored/restarted, diagnostics remain, and no unknown prior identity is invented. | guardian bad-health rollback and read-only release cases |
| HGB-048 | TTS, Omni, model-native CLI, and resource-native children share one exact distro registry and cgroup leaf while H2 remains resource authority. PID reuse or inaccessible identity never authorizes an unsafe kill. | distro containment, governed execution, and supervisor cases |
| HGB-049 | Product shutdown uses one durable instance/shutdown identity, logical participants, exact PID/start tokens, and atomic cgroup kill; clean means no registered or kernel-leaf survivor. Standard unified and WSL hybrid cgroup-v2 layouts are explicit. | distro runtime, portable contract, and live cgroup qualifier |
| HGB-050 | A missing feature is assembled, qualified, promoted, runtime-verified, and used to resume its original operation; a forced bad candidate rolls back and whole-distro shutdown closes every real child. | `test_h4_transactional_self_build_qualification.py` |

## Benchmarked learning and policy-promotion gate

ADR 0021 makes evidence quality, holdout integrity, and reversible learned
artifacts part of canonical harness correctness:

| ID | Required behavior | Required executable evidence |
| --- | --- | --- |
| HGB-051 | Learning trajectories are bounded and content-free, retain step-local action/evidence hashes, latency/resource/provider cost, repair and review facts, and bind outcome, quality, user acceptance, policy, build, and workload identity. Successful ordinary production chats capture one non-promotable trajectory with `user_acceptance=not_observed`; no prompt or answer text is retained. | learning trajectory strictness, immutable replay, production-chat capture, cost, tamper, and live provider cases |
| HGB-052 | A held-out gate freezes at least 20 exact paired cases and fixture identity before evaluation; proposer, evaluator, and reviewer differ, and the review binds the exact baseline and candidate result manifests. | policy gate identity, manifest, missing-case, review-binding, and schema cases |
| HGB-053 | Acceptance and quality non-regression precede performance. Faster or cheaper failure is not a win, and promotion requires the declared floor plus an exact statistically credible paired result. | speed-win, quality-regression, faster-failure, insufficient-pair, and sign-test cases |
| HGB-054 | Offline policy simulation consumes only explicit acyclic tasks and fixed time/memory/parallelism budgets. Policy content is strict data and launches no provider, model, process, or GPU work. | offline simulator determinism, cycle, strict policy, time, memory, and fixture-schema cases |
| HGB-055 | Historical failures are immutable content-addressed fixtures with frozen development/held-out ownership. Held-out content cannot train a candidate, candidate provenance cannot include it, and a replay requires the exact exposed evaluator. | curriculum split, provenance collision/leakage, exposure, replay, mutation, and restart cases |
| HGB-056 | A learned artifact remains shadow-only until held-out and historical evidence qualify it. Only explicit canary assignments see it; all canaries must pass, the baseline cannot drift, and exact content is rehashed before activation. | learned artifact shadow, assignment, failure, evidence, path, content, and lifecycle cases |
| HGB-057 | Qualification evidence, lifecycle transitions, active identity, and prior identity survive reconstruction. A rollback restores the exact prior candidate after activation. | learned authority restart/ledger/rollback cases |
| HGB-058 | The frozen controlled H5 fixture produces complete paired evidence, independent review, historical replay, canary isolation, activation, restart, and exact rollback without claiming semantic or competitor superiority. | `test_h5_benchmarked_learning_qualification.py` |

## Ecosystem and installed-product gate

ADR 0022 projects H1-H5 through bounded ecosystem and product boundaries
without duplicating their authorities:

| ID | Required behavior | Required executable evidence |
| --- | --- | --- |
| HGB-059 | An Agent Skills-compatible package is imported only from bounded regular files under its source root, stored immutably by content hash, and keeps scripts/assets inert. Publication requires exact H5 qualification and independent review and never mutates live routing implicitly. | agent-skill package import, traversal/link/tamper, qualification, publication, and restart cases |
| HGB-060 | MCP negotiation, tool discovery, and tool calls are strict bounded projections over the H3 headless API. Caller scope, canonical result identity, errors, and versions remain exact; the adapter creates no listener or second authority. | MCP success/scope/malformed/version/schema cases in `test_headless_harness_api.py` |
| HGB-061 | ACP v1 new/load/prompt/cancel binds external sessions to the canonical model runtime, confines workspace roots, streams typed updates, replays exact new requests, survives restart, and rejects optional unqualified MCP/additional-directory injection and registry tamper. | `test_acp_server.py` |
| HGB-062 | A remote node is eligible only under explicit pairing, transport proof, matching identity/peer, fresh monotonic attestation, ready health, declared role/capability/data class, and capacity ceiling. Revoked, stale, or unhealthy status advertises zero slots. | remote-node proof/overclaim/health/stale/scope/revocation/status cases |
| HGB-063 | Remote work reserves its node provider slot through H2, binds an external activity, and requires both remote and H2 fencing. Transport loss retains capacity as cleanup-required until a signed terminal receipt closes the exact assignment. | remote admission/completion, transport-loss, restart/replay, tamper, and schema cases |
| HGB-064 | Product doctor distinguishes source warning from installed failure and checks product/lock/Python/no-venv/directories/release/cgroup/component/broker/log coherence. Every report and diagnostic ZIP is bounded, exact-hashed, credential-redacted, manifested, deterministic, and no-overwrite. | product doctor and diagnostic bundle cases |
| HGB-065 | Update projection executes no command, exposes qualification and expensive-work blockers, and observes a stable empty installed-state without creating storage. First-install plan identity cannot drift merely because time passed. | product projection, empty observation, and CLI no-write cases |
| HGB-066 | The base Linux installer consumes only the qualified core lock and does not eagerly install historical TQ, vLLM, Torch, TTS, Omni, ComfyUI, browser, or CLI graphs. | portable packaging contract and doctor lean-core cases |
| HGB-067 | A qualified native archive binds exact target, artifact, payload paths/bytes/hashes/modes, and probe output. Undeclared members, links, traversal, digest/target drift, or failed prepared/committed proof roll back without installed-state mutation. | `test_qualified_native_component.py` and component transaction recovery cases |
| HGB-068 | Native component proof runs through H2's fenced no-shell native-process authority, and built-wheel exports plus nested lock/contract data match the source product boundary. | real H2 probe, packaging contract, root-import, and isolated built-wheel qualification |
| HGB-069 | Installed replacement binds exactly six declared envelope paths to file bytes/hashes, one expected active build, one candidate build, one recovery handoff, and one exact request-hash approval. Preparation cannot promote, and link/traversal/cross-volume/drift cases fail closed. | installed-product replacement unit/schema/wheel/portable cases |
| HGB-070 | A small compiled guardian outside the replaceable runtime owns one exact mutex, strict bounded native state, independent SHA-256, exact child monitoring, loopback build identity, and tell-all native events; it owns no model, agent, scheduler, shell, installer, or UI logic. | Rust unit/clippy/fixture and portable contract cases |
| HGB-071 | The guardian independently rehashes active and candidate envelopes, durably journals each file, activates only after all six verify, recovers interrupted switching, and can restore only the exact prior manifest. | successful apply, tamper rejection, automatic rollback, restart recovery, and real-envelope apply/rollback evidence |
| HGB-072 | Recovery handoff crosses Windows/WSL only as a bounded regular file with expected SHA and exact acknowledgement. Failed health stops the exact runtime and AR WSL distro, retries only to a declared maximum, enters explicit safe mode, and clears only for the exact active build. | handoff acknowledgement, WSLENV direction, health regression, restart-limit, safe-mode, and clear cases |
| HGB-073 | A promoted portable generation contains the stable guardian, replaceable runtime, bootstrapped active state, direct one-Python Linux rootfs, no venv/build toolchain/donor runtime, and retained prior visible envelope. Relocation and visible status must pass without UI/model/GPU use. | fresh wheel/rootfs relocation, real 1.24 GB transaction, visible-promotion, status, and release evidence |
| HGB-074 | A model may request a candidate command only by exact sealed candidate/build/check identity. Executable, argv, cwd, timeout, resources, environment, evaluator, reviewer, guardian, and promotion remain host-owned reviewed data. | reviewed candidate command catalog/runner and closed-schema cases |
| HGB-075 | Candidate commands are visible only to the repository self-build role with the command-test skill and exact authority; every effect requires an exact durable approval plus the live H3 workload and H2 lease/fence. | routing, filtering, approval, bad-binding, and bad-build cases |
| HGB-076 | A nested command borrows its caller-owned H2 workload lease without double reservation or premature release, yet every native child still has exact process identity, no-shell execution, bounded output, cancellation/timeout termination, and confirmed cleanup. | borrowed native-process, cancel, timeout, and residue cases |
| HGB-077 | Completed, non-zero, timeout, cancel, and output-limit outcomes are explicit evidence. Only a clean zero exit passes preflight, and preflight never claims authoritative H4 qualification, review, or promotion. | candidate command result/schema/status cases |
| HGB-078 | A repeated terminal invocation reuses the exact receipt without another process. A crash after native execution but before terminal tool evidence is indeterminate after restart and is never automatically rerun. | replay and simulated-crash qualification cases |
| HGB-079 | Exact executable, source, candidate, native log, catalog, and result identities are reverified around execution; mutation fails closed and every attempt emits correlated tell-all operation evidence. | executable/candidate/source mutation and debug-log cases |
| HGB-080 | A capsule with an exact model-route reference resolves that route again at ordinary or recursive dispatch. Fixed routes select their exact harness executor; dynamic routes fence fleet generation, configuration, active health, and nonblocking capacity. Missing or changed truth fails closed without a bootstrap-provider fallback, while explicitly unbound and legacy capsules retain bootstrap behavior. | route-bound chat/recursive dispatch, dynamic fleet fencing, legacy snapshot, no-fallback, and CLI composition cases |
| HGB-081 | Fleet status names the global scheduler as the only queue owner for scheduled work, derives pressure from ready-but-unadmitted work, and never invents private-worker queues. A call already part of a running task may wait for a slot, in its route's line or for a broker release when it is a chat turn; both report it as `queued_invocation_count` and admit nothing themselves. The broker keeps a per-provider count of waiting chats so batch work yields while a provider slot is all such a chat lacks. That count holds no work and orders nothing. | inference fleet status ownership, pressure, incomplete-dimension, and schema cases |
| HGB-082 | A managed workspace checkpoint contains only explicit bounded repository-relative regular files, survives restart by content hash, compares exact added/deleted/modified/mode-changed state, and can become a promotion candidate only through an independent immutable review; review never applies changes. | workspace experiment capture, compare, review, traversal/link/drift/tamper, restart, and application-service cases |
| HGB-083 | Git publication is available only for a real worktree and an exact independently approved workspace candidate. A second independent review binds base head, branch, credential-free remote, selected file hashes, message, resources, and timeout before approval-gated commit/push/verify tools become visible; force, broad staging, deletion, filters, drift, and replay ambiguity fail closed. | Git publication authority, mediated runner, catalog visibility, receipt, cleanup, and application-service cases |
| HGB-084 | An active H5-qualified prompt-only skill gains a production worker phase only through an exact route draft and a different reviewing principal. The route survives restart, takes effect only at harness start, revalidates publication evidence on every bind, disappears from the effective policy after learned-artifact rollback, and exposes no generic skill executor. | published-skill routing authority, service, startup composition, idempotent retry, rollback, tamper, and route-binding cases |

CLI success by itself is not evidence that role or skill routing is correct;
the canonical routing receipt and its deterministic gates remain required.

## Focused command

```text
python -m pytest -q tests/foundation/test_harness_event_store.py tests/foundation/test_harness_context.py tests/foundation/test_harness_artifacts.py tests/foundation/test_harness_contract_schemas.py tests/foundation/test_harness_routing.py tests/foundation/test_model_provider.py tests/foundation/test_native_cli_provider.py tests/foundation/test_model_harness_runtime.py tests/foundation/test_model_harness_live_composition.py tests/foundation/test_harness_bootstrap.py tests/foundation/test_served_ui.py tests/foundation/test_operation_authority.py tests/foundation/test_conversation_authority.py tests/foundation/test_repository_import_coherence.py tests/test_cli.py
```

The reproducible focused H2 command is:

```text
python -m pytest -q tests/foundation/test_global_provider_quota.py tests/foundation/test_global_resource_broker.py tests/foundation/test_global_resource_contract_schema.py tests/foundation/test_global_resource_preemption.py tests/foundation/test_global_work_scheduler.py tests/foundation/test_global_work_scheduler_schema.py tests/foundation/test_harness_bootstrap.py tests/foundation/test_model_harness_runtime.py tests/foundation/test_resource_concurrency_tuning.py tests/foundation/test_resource_governed_execution.py tests/foundation/test_resource_governed_native_process.py tests/foundation/test_system_resource_observer.py tests/foundation/test_tts_global_resource_lifecycle.py
```

The reproducible focused H3 command is:

```text
python -m pytest -q tests/foundation/test_harness_event_store.py tests/foundation/test_durable_agent_graph.py tests/foundation/test_durable_operation_graph.py tests/foundation/test_context_checkpoint.py tests/foundation/test_implementation_graph.py tests/foundation/test_historical_archive.py tests/foundation/test_headless_harness_api.py tests/foundation/test_model_harness_runtime.py tests/foundation/test_repository_import_coherence.py tests/foundation/test_h3_harness_qualification.py
```

The reproducible focused H4 command is recorded verbatim in
`docs/qualification/2026-08-28-h4-transactional-self-build.json`; it covers 90
workspace, qualification, guardian, containment, supervisor, CLI, packaging,
and integrated H4 cases.

The reproducible focused H5 command is recorded verbatim in
`docs/qualification/2026-08-28-h5-benchmarked-learning.json`; it covers 22
trajectory, policy-evaluation, artifact-lifecycle, offline-simulator,
historical-curriculum, and integrated H5 cases.

The reproducible focused H6 command is recorded verbatim in
`docs/qualification/2026-08-28-h6-ecosystem-product.json`; it covers 96 Agent
Skills, MCP, ACP, remote-node, doctor/update/diagnostics, exact native
component, transaction, optional-component, CLI, and packaging cases.

Run broad Ruff and full pytest at the integration boundary. A deterministic
fake proves control semantics only. It is not evidence of answer quality,
provider suitability, or superiority over another harness.

The 2026-08-27 ADR 0016 closing run reported 123 passed and 2 platform skips
for the then-current focused command in 21.07 seconds; its repository-wide gate
reported 1,170 passed and 5 platform skips. After ADR 0017 routing and native-
CLI coverage was added, the expanded H0/H1 command above reported 145 passed
and 2 platform skips in 24.04 seconds; its repository-wide gate reported 1,192
passed and 5 platform skips in 96.01 seconds. After ADR 0018, the focused H2
command reports 112 passed in 18.73 seconds and the repository-wide gate
reports 1,283 passed, 5 platform skips, and 399 passed subtests in 104.90
seconds. Broad Ruff is clean. These are source/test-harness timings on the
Windows development Python 3.13.11 with pytest 9.1.1, not a benchmark of the
portable distro's CPython 3.14.7 or a local model.

After ADR 0019, the focused H3 command reports 66 passed and 1 expected
platform skip in 17.31 seconds. The integrated restart/passivation/restore
qualification reports 1 passed in 1.86 seconds. Broad H3 Ruff is clean. No
model, GPU, provider credential, new listener, second Python, venv, or UI was
used. The repository-wide closing result is maintained in the H3 report and
machine-readable qualification record after the final integration run.

After ADR 0020, the focused H4 command reports 90 passed in 20.27 seconds and
the integrated missing-feature/good-promotion/bad-rollback case passes. Broad
H4 Ruff is clean. A live WSL cgroup-v2 child attach/atomic-kill check reports
zero survivors. No model, GPU, credential, listener, second Python, venv, or UI
was used.

After ADR 0021, the focused H5 command reports 22 passed in 2.21 seconds and
the broad backend gate reports 1,290 passed, 5 expected skips, and 353 passed
subtests in 84.60 seconds. Broad H5 Ruff is clean. The controlled 20-case
offline planner gate reports 20 wins, no acceptance or quality regressions,
three historical-failure replays, three passing canaries, restart, and exact
rollback. This qualifies the mechanism only; it is not evidence of semantic
or competitor superiority. No model, GPU, credential, listener, second Python,
venv, or UI was used.

After ADR 0022, the focused H6/product command reports 96 passed and 2 expected
platform skips in 10.59 seconds. The broad backend gate reports 1,323 passed,
6 expected skips, and 353 passed subtests in 90.93 seconds. Broad Ruff is
clean, and an isolated built wheel contains the public ecosystem exports plus
the nested exact component lock/contract. The official Codex 0.150.1 Linux
archive was hash checked and version-probed in Ubuntu, then removed. No model,
GPU, provider credential/inference, listener, port, second Python, venv,
optional product install, or UI was used.

## Performance and resource evidence

Every real adapter result records wall latency, time to first token when
streaming, token usage when supplied by the provider, request bytes, response
bytes, observed process CPU time during the exchange, and process peak RSS when
the platform exposes it. These values are included in canonical results and
structured completion logs.

The first local HTTP transport tests prove that this telemetry is populated and
bounded. They are not a representative model baseline. The first qualified
worker/reviewer route must add a durable benchmark result containing at least:

- exact AR build, provider, endpoint class, requested and observed model;
- cold and warm ordinary-chat latency and time to first token;
- cold and warm durable-operation wall time;
- prompt/completion tokens, request/response bytes, process CPU, peak RSS, and
  external engine CPU/RAM/VRAM observations from the future resource authority;
- artifact/evidence/review outcome and quality rubric result;
- cancellation latency, restart behavior, and concurrency level;
- corpus revision, repetitions, percentile method, failures, and environment.

No fixed latency target or competitor score is invented before a qualified real
route and representative hardware are selected. H0's broader coding, research,
browser, install, media, recovery, self-build, and concurrency corpus remains
open. ADR 0018 now supplies the global resource authority for external engine
CPU/RAM/GPU/I/O admission and attribution; process peak RSS in an adapter is
observation, not a second resource authority. CPU-only evidence is stored at
`docs/qualification/2026-08-27-h2-global-resource-concurrency.json`; real
GPU/VRAM and mixed-engine qualification remains deliberately open.
