# Agent Rocko unified harness completion report

Date: 2026-08-29

Status: current source implementation and proportional integration gate pass;
no visual UI, model loading, GPU work, optional-pack installation, portable
rebuild, or root-envelope promotion was performed.

## Direct result

The bounded local convergence campaign is complete. The production master and
sub-orchestrator chat path now uses the TQ-derived H1/H2/H3 mediated-tool
architecture to reach the complete request-ready Agent Rocko application
service surface. TQ/harness, TTS, Omni, ComfyUI, VME, and the shared product
foundation are exposed as one governed system, not as stacked embedded apps or
separate API bridges.

This closes the two most important gaps in the earlier audit:

1. ordinary master/sub chat can now use canonical mediated tools; and
2. recursive workloads use the mediated runner when their exact role/skill
   route exposes tools.

It also proves the ordinary guarded self-build entry path with the real
`self_build.manage` authority: a model requests a capability-gap assessment,
the turn pauses before the handler runs, an exact invocation is approved, and
the same durable request resumes without repeating the provider's first turn.

## What is implemented

### One unified tool and API authority

- Every currently request-ready application capability can become one sealed
  model tool backed by the exact same frozen `ApplicationServiceRegistry` used
  by authenticated remote clients.
- In-process Rocko calls do not loop through HTTP. Independent clients retain
  the full generated API on the existing single ingress.
- No second bridge, API authority, scheduler, resource broker, lifecycle
  owner, public port, Python, or environment was added.
- `harness.chat` and `orchestrators.chat` are excluded from model tools so the
  provider cannot recursively enter chat.
- Master `rocko` sees all request-ready registered capabilities. Children see
  only exact assigned capability IDs.
- Payload and result sizes, deadlines, cancellation, scopes, principal IDs,
  and JSON shape are bounded and revalidated at dispatch.

### Exact effects and durable continuation

- A fixed reviewed allowlist identifies observational services. New or mixed
  capabilities fail closed as effects.
- Read-only calls execute directly. An effect records an exact invocation and
  pauses before its application handler runs.
- Approval binds the invocation hash, arguments, implementation, catalog,
  routing receipt, operation/workload/attempt, H2 lease/fence, authenticated
  approver, and expiration.
- Resending the identical capsule, request, and prompt after approval resumes
  the durable turn. The first provider turn is not executed again.
- Success finishes the H3 workload and releases H2 resources. Failures close
  visibly. Oversized output directs the model to narrower reads, artifacts, or
  streams.
- Authenticated `orchestrators.chat` supports `send`, `pending`, `status`, and
  `approve`; callers cannot provide a different approver identity.

### Master, workers, roles, and skills

- Routing policy 1.7.0 contains 11 roles, 12 qualified first-party skills, and
  11 deterministic phase routes.
- Primary chat selects unified application services plus bounded repository
  hash, UTF-8 range-read, and literal-search tools. It has no generic shell and
  no repository write authority.
- The application-service worker route can call only observational services
  assigned to its capsule.
- Repository-tool and application-service workers run through the existing
  mediated multi-turn runner under their supervisor-owned H2 lease.
- Reviewers remain independent. A recursive effect request cannot bypass
  approval; AR fails it visibly rather than guessing user intent.

### Unified operational self-awareness

The live self-model now reports:

- exact build, source, Python executable/version, venv observation, platform,
  process, owned processes, and configuration contradictions;
- one application registry and the exact internal/remote convergence state;
- every capability exactly once across six calculated views: Agent/TQ-derived
  harness, TTS/speech, Omni Studio, ComfyUI, Video Maker Editor, and shared
  foundation;
- live available/degraded/unavailable, request-ready, and partial totals for
  each view;
- the exact routing-policy identity/hash, role/skill/phase inventories, and
  non-secret worker/reviewer route identities;
- application-only and complete master-chat tool catalogs, including
  read/effect counts and catalog hash;
- durable graph, resource, implementation, and guarded self-build state.

These views do not duplicate registries or donor services. They are generated
from the one live registry.

### Robustness repairs

- Durable reconstruction now preserves normalized provider tool calls instead
  of dropping them from replayed results.
- The generated API example package now documents inspection of a paused
  orchestrator tool approval. OpenAPI and its hashed manifest were regenerated
  from the same source catalog.
- Whole-repository Ruff is clean. The former 43 E402 findings were confirmed
  as intentional TTS engine-local path bootstrap and optional feature-local
  imports; narrow documented file-level exceptions preserve behavior.

## Verification

Focused adaptation gate:

- 51 tests passed after correcting one stale assertion that did not account
  for the newly selected repository tools.
- Additional exact self-build chat proof passed independently.
- Tests use scripted providers and test service handlers only.

Proportional integration gate:

- **1,727 passed, 6 skipped, 399 subtests passed in 408.08 seconds**.
- `python -m ruff check .`: passed.
- `python -m compileall -q src/agent_rocko engines packaging`: passed.

No model was loaded, no GPU was used, no donor distro was started, and no live
Codex/Grok/network/browser/computer/creator backend was invoked.

## Updated completeness assessment

Ratings distinguish a finished local mechanism from the entire future product:

| Scope | Current rating | Direct meaning |
| --- | ---: | --- |
| This bounded unified service-tool/chat adaptation | **10/10** | Implemented, focused-tested, and full-suite clean. |
| Unified self-awareness and CEO/master-sub composition | **9.6/10** | One live fabric, complete domain truth, ordinary tools, exact effects, and guarded self-build entry are composed. |
| Critical TQ architectural transfer | **9.9/10** | The singular event/resource/operation/tool/review architecture is transferred; recursive effect pause is deliberately not invented. |
| Complete TQ behavior breadth | **6.5/10** | AR now reaches all ready product services, but TQ's 282-tool/profile/browser/connector breadth is not blindly copied. |
| Combined TQ-to-AR transfer | **8.8/10** | Critical semantics dominate, with genuine breadth still remaining. |
| Planned H0-H6 harness | **9.0/10** | H1-H4 are strong; real H5 policy consumption and H6 live ecosystem breadth remain. |
| Whole envisioned non-UI Agent Rocko product | **7.8/10** | Harness convergence improved; uninstalled creator engines, advanced VME parity, optional installers, and live qualification remain real denominator. |
| Neutral proof that AR beats outside harnesses | **0/10** | No equivalent-task competitor benchmark has run, so no superiority claim is made. |

The first row is the honest 10/10 achieved in this campaign. The later rows
must not be relabeled 10/10 until their actual behavior and evidence exist.

## Remaining real gates

These are not reasons to weaken or undo the completed composition:

- full TQ browser/computer/connector/profile/tool breadth needs exact
  production backend bindings and qualifications, not decorator-count copying;
- recursive effectful workers need an explicit durable paused-workload state
  and supervisor transition contract before approval can be supported safely;
- H5 needs a real semantic skill/routing/context/model policy to pass held-out
  evaluation, canary, activation, ordinary-runtime consumption, and rollback;
- live Grok and broader provider routes remain unproven;
- optional vLLM/llama.cpp, TTS, Omni/ComfyUI, and creator packs still require
  their own installers, dependency qualification, lifecycle, outputs, cleanup,
  and quality evidence;
- advanced VME and shared finished-media donor parity remains incomplete;
- GPU/mixed-workload/perceptual/soak and neutral competitor evidence remain
  deferred;
- current source has not yet been rebuilt into a new qualified portable
  generation or promoted into the older root-facing guardian envelope;
- visual UI remains untouched and still requires advance discussion with the
  user.

Inventing providers, copying unqualified donor tools, auto-approving effects,
or calling route declarations execution would raise a number while lowering
the product's actual quality. Those alternatives remain rejected under **No
fancy precarious voodoo code** and **Speed is King; Quality is God**.

## Governing references

- ADR 0041: `docs/decisions/0041-unified-mediated-application-service-tools.md`;
- implementation guide:
  `docs/foundation/unified-mediated-application-services.md`;
- current directives: `CURRENT-USER-DIRECTIVES.md`;
- historical pre-campaign audit:
  `docs/reports/ui/2026-08-29-AR-FULL-NON-UI-COMPLETENESS-AUDIT.md`.

## TQ same-turn tool-effect dedup extension, 2026-08-31

The existing mediated model-tool runner now retains TQ's proven duplicate-
effect protection without copying its agent loop. For each already-bounded
provider turn, raw call-ID uniqueness is validated before one linear pass keeps
the first call for each resolved tool ID/version plus canonical finite JSON
arguments. The resulting tuple is used consistently for counts, assistant
transcript, approvals, invocation identities, receipts, and tool-result
messages. The immutable raw provider artifact still contains every observed
call, and restart/replay deterministically derives the same effective tuple.

This never deduplicates different arguments, different resolved tools, or
identical calls on separate turns. It fabricates no receipt for a dropped call.
Focused evidence is 29 passing mediated-tool tests, including effectful exact-
approval resume and terminal replay; Ruff is clean. The change added no schema,
service, port, process, dependency, model/GPU work, cache, Python, venv, UI, or
framework.

## TQ workspace-manifest direct port, 2026-08-31

The existing mediated repository surface now includes `repository.manifest`,
a direct AR-owned adaptation of TQ's `system_workspace_manifest`. It reuses the
same repository authority/skill, sealed registry, durable receipts, CAS result
artifact, cancellation signal, and stable-path boundary. It adds no parallel
orchestrator, dispatcher, daemon, index, port, process, dependency, or UI.

The tool returns no contents or absolute paths. File/directory and extension
counts, samples, largest-file rows, exclusion counts, and every truncation are
bounded and explicit. Hidden entries default off; donor cache/dependency-tree
exclusions remain. The shared search walker now has a pre-sort total-entry cap,
Windows reparse-point defense, repeat containment/identity validation, and
cooperative cancellation. Manifest and search projections stay within their
existing 60-KiB result contracts. The complete mediated-tool gate is 37 passed
with clean targeted Ruff.

## TQ safe-regex search direct port, 2026-08-31

`repository.search` version `1.1.0` now adds the donor's restricted
`safe_regex_v1` option under the existing literal-search implementation and
authority plane. Unsafe constructs fail before traversal; accepted fixed-width
regex lines have 64-KiB and nine-second controls; every line checks
cancellation. Literal mode stays default and preserves Unicode casefold
semantics with original-coordinate previews. All repository file opens require
single-link regular files.

The complete mediated-tool gate passes 55 tests and the exact headless plus
self-awareness catalog checks pass two tests, with clean targeted Ruff. No
index, map, parser, framework, UI, dependency, process, model/GPU work, network,
port, role, skill, route, or service was introduced.

## TQ local-reference audit direct port, 2026-08-31

One more bounded everyday TQ behavior is now production-wired through AR's
existing mediated-tool plane. `repository.local_ref_audit` checks exact HTML
`href`/`src`, CSS `url()`, and complete unescaped static-string JavaScript
`fetch`/`import` forms for missing local targets. It reports deliberately
incomplete language coverage, fails closed for ambiguous/dynamic syntax, and
returns neither file contents nor absolute paths.

Entity/percent normalization and query/fragment removal occur before portable
containment. Traversal, absolute/drive paths, symlink/reparse/multi-link files,
unstable identities, Windows ADS/device ambiguity, and file, byte, reference,
token, and result overages remain bounded. The tool reuses the existing
repository authority, skill, catalog, receipt, artifact, and cancellation
planes. The complete mediated-tool file plus exact headless catalog gate passes
63 tests and targeted Ruff is clean; no index, parser framework, service,
process, dependency, route, port, UI, model/GPU work, Python, or venv was added.

## First immutable published-skill activation audit, 2026-08-31

The safest first specialization remains the retained read-only
`safety-boundary-audit` skill on the existing
`operation.repository-analysis.worker` route. Its instructions request no
tools, prohibit mutation and destructive probes, and fit the route's fixed
`repository.read` authority without widening the worker registry. Activation
is intentionally **not** claimed: the donor material is still
`preserved_unqualified`, there is no seeded production H5 publication receipt,
`resolve_published()` does not yet retain the full package/review receipt, and
durable workloads do not yet bind an immutable activation receipt/effective
policy.

The eventual bounded seam is one explicit activation ID pinned to the exact
published package, instruction, artifact, reviewer, role, authority, and empty
tool hashes. Missing, changed, rolled-back, tool-requesting, or authority-
widening publications must fail before H2/model admission; there is no keyword
auto-routing, generic `run_skill`, Markdown execution, companion-file
execution, or fallback. Until a real independent H5 publication exists, the
current searchable-only state is the truthful product behavior.
