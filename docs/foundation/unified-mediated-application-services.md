# Unified mediated application services

Agent Rocko has one application-service registry. Trusted in-process callers
and authenticated remote clients use the same capability definitions, status
providers, scopes, handlers, audit path, and results. Model-driven work is an
additional governed projection of that registry, not another bridge.

## Ordinary master and sub-orchestrator chat

For a request-ready capability, AR registers one sealed mediated tool named
from its exact capability ID. The provider sees a bounded JSON-string payload
contract. The handler decodes finite JSON and invokes the owning application
service directly in process under a capsule identity with only the scopes that
service requires.

The master `rocko` capsule receives all currently request-ready services. A
sub-orchestrator receives only its immutable assigned capability IDs. Both
remain constrained by the selected role and skill route. Recursive chat entry
is always excluded. Master chat also receives the existing bounded repository
hash, UTF-8 range-read, and literal-search tools. Those tools are read-only,
workspace-contained, symlink-safe, byte-bounded, and do not expose a shell.

A capsule may also carry one optional exact `model_route_ref`. Inference-team
adoption persists the reviewed route on each role capsule. Ordinary chat and
recursive worker/reviewer dispatch resolve a bound route at execution time:
the two canonical fixed route references select their exact harness executor,
while a dynamic local route resolves through the singular inference-fleet
owner with expected worker generation and configuration hash. Missing,
changed, unhealthy, or immediately capacity-exhausted routes fail closed and
never fall back to the bootstrap provider. Only explicitly unbound capsules
retain bootstrap worker/reviewer behavior. Older schema-v1 capsule snapshots
without `model_route_ref` remain readable as unbound.

The explicit whole-capability observational set currently covers capability
discovery, health, contracts, artifacts, component reads, operations,
resources, settings, logs, observability, history, and orchestrator reads.
Everything else is effectful unless it has an explicit reviewed mixed-action
projection. A new mixed capability fails closed until both action sets are
declared; action names are never guessed from their spelling.

Two mixed public capabilities currently have exact model-tool projections.
`models.fleet` keeps `capabilities`, `load_plan`, `presets`, `route_status`,
`routes`, `select`, `status`, `team_catalog`, `team_plan`, and `team_status` on
`application.models.fleet`; `load`, `route_release`, `team_apply`, and
`team_release` exist only on approval-bearing
`application.models.fleet.effects`. `browser.control` keeps only `status` and
owner-scoped `session.list` on its read projection; every other browser action
exists only on its effect projection. Each handler rejects an action outside
its sealed projection, so a payload confirmation cannot replace mediated
approval.

An effectful request records a sealed invocation and pauses the durable chat
turn before the application handler runs. The caller can inspect pending state,
approve the exact invocation hash with an expiration, and resend the identical
capsule/request/prompt identity. AR resumes from durable state; it does not
repeat the first provider turn. A changed prompt, authority context, route,
tool definition, arguments, workload attempt, lease, or hash is rejected.

This is also the natural-language entry to self-building: an ordinary Rocko
chat can select `self_build.manage` actions through the same tool catalog. It
does not use regex intent guessing or a second conversational planner. The
provider still has to make explicit typed calls, and each effectful call still
pauses for exact approval.

## Recursive operation workers

Dependency-ready H3 workloads continue to run under the one H2 lease and exact
capsule route. A repository-tool worker receives the established bounded
repository tools. An application-service worker receives only observational
application tools because its role has no effect authority. Reviewers remain
independent and receive tools only when their explicit route permits them.

Route resolution is repeated at recursive dispatch rather than cached from
planning. Dynamic inference acquires capacity nonblockingly through the
existing fleet owner and fences the exact route generation/configuration for
that invocation. A route change after planning therefore stops the workload
visibly without executing either bootstrap worker or reviewer.

Specialist roles do not inherit the generic application-service skill. The
current explicit specialist bridge is
`application.browser.control.observe`: only a browser specialist with the
exact browser authority and skill can see it, and it permits only `status` and
owner-scoped `session.list`. Other specialists cannot see it. No recursive
specialist receives a browser mutation tool.

No hidden worker turns an effect request into an approval. If a recursive route
ever encounters an effect requiring approval, it fails visibly. Extending H3
with a durable paused-workload state would be a separate explicit contract, not
an exception-driven shortcut.

## Guarded self-build continuation

After gap assessment, proposal, candidate sealing, qualification, and
independent review, `promotion_handoff` creates a durable path-free artifact.
It binds the original operation, recovery checkpoint, candidate build/tree/
manifest/plan/SBOM/dependency identities, qualification result, reviewer and
evidence, the exact six-file portable-envelope contract, and the native
guardian identity. Repeating the same request after restart returns the same
handoff; a different checkpoint or principal fails closed.

The handoff does not build the portable envelope, arm the guardian, stop the
runtime, or promote anything. A host-side portable builder must produce and
independently qualify the complete envelope, after which the native guardian
alone owns switching, readiness, rollback, restart, and objective recovery.

## Unified self-awareness

`implementation.read` action `self_model` reports:

- exact build/runtime/process and one-Python/no-venv observations;
- application capability totals and live readiness;
- six complete domain views: Agent/TQ harness, TTS, Omni, ComfyUI, VME, and
  shared foundation;
- proof that every registered capability belongs to exactly one domain view;
- the master mediated-tool count and read/effect split;
- the canonical routing policy identity/hash plus exact role, skill, and phase
  inventories and non-secret provider identities;
- implementation/resource/agent/self-build state and configuration
  contradictions.

These domain views do not create six registries. They are calculated from the
one frozen registry so direct, model-mediated, and remote truth cannot drift.

## Remote sequence

Remote clients use the existing `/api/v1/orchestrators/chat` route:

1. `send` a capsule ID, request ID, and prompt.
2. If the result is `waiting_approval`, call `pending` or `status` and inspect
   the exact invocation and hash.
3. Call `approve` with that invocation ID/hash, a fresh approval ID, and a
   bounded expiration. The authenticated principal becomes the approver.
4. Repeat `send` with the exact original identity and prompt to resume.

Read-only calls normally complete during step 1. An independent client may
also bypass the harness entirely and invoke any authorized application service
directly through the generated native API.

## Verification boundary

The adaptation tests use scripted providers and in-memory/test application
handlers. They prove catalog scoping, same-registry invocation, exact approval,
no preapproval effect, replay without duplicate provider execution, recursive
read-only routing, H2 closure, self-model coverage, and generated API contract
coherence. They load no model and use no GPU.
