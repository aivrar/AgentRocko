# ADR 0024: Canonical mediated tools and durable provider turns

Status: accepted, extended on 2026-08-31, and live-qualified on 2026-08-28.

## Context

TQ proved useful tool ideas--strict schemas, default-deny permissions, explicit
approvals, prepared/terminal receipts, duplicate suppression, and crash
ambiguity--but it also accumulated parallel registries and execution paths.
Agent Rocko already has canonical H1 routing, the H2 global resource broker,
the H3 durable operation graph/event store, immutable artifacts, containment,
headless control, and comprehensive operation logging. Copying TQ's entire tool
runtime would create a second scheduler and authority system.

The user also requires "Speed is King, Quality is God," comprehensive tell-all
logs, and no fancy precarious voodoo code. Provider tool syntax therefore
cannot itself grant authority or bypass AR's durable operation boundaries.

## Decision

Agent Rocko owns one explicit, seal-once mediated tool registry. Definitions
and handlers are registered separately without decorators or ambient
singletons. Every definition has an exact version, closed bounded argument
schema, effect classification, authority ceiling, required selected skills,
result bound, and approval policy. Any workspace write or external effect
requires exact approval.

The read-only built-ins are `repository.file_hash`,
`repository.local_ref_audit`, `repository.manifest`, `repository.read_range`,
and `repository.search`. They operate only on bounded
regular non-link files beneath the assigned workspace and refuse absolute
paths, traversal, symlinks, Windows reparse points, escapes, unstable identity,
or excessive sizes, lines, directories, entries, files, bytes, or results.
Manifest output is content-free and excludes hidden/VCS/dependency/venv/cache
trees by default.

The default registry remains read-only. When explicitly configured with an H4
`MediatedSelfBuildCandidatePreparer`, it additionally exposes
`repository.self_build_status` and the exact-approval
`repository.prepare_candidate_file`. The latter accepts one bounded exact add,
replace, or delete action and delegates to H4's content-addressed workspace
assembler. It never edits or promotes running source. Candidate qualification,
review, and guardian promotion remain separate authorities.

Dispatch is allowed only when all of these agree:

- the invocation's H1 routing receipt hash, role, selected skills, and
  definition authority ceiling;
- the active H3 operation, workload, attempt, owner, state, lease ID, and
  fencing token;
- the live H2 lease receipt, expiry, operation/workload attribution, owner,
  and fence;
- the sealed catalog and exact tool version;
- the closed argument schema;
- an unexpired durable approval bound to the exact invocation SHA-256 when
  required.

The event sequence is explicit: approval-required/approved when applicable,
prepared, then exactly one succeeded, failed, or indeterminate terminal event.
Results are immutable content-addressed artifacts. A terminal invocation
replays its stored result and receipt without running the handler. A prepared
invocation without terminal evidence becomes indeterminate and is never
blindly rerun. Reusing an invocation ID with changed arguments or authority is
indeterminate.

OpenAI-compatible and native Codex/Grok provider boundaries use
provider-neutral bounded tool definitions and calls. Provider-safe names are
projections only; they map back to canonical tool IDs before dispatch. Unknown
names, malformed JSON, duplicate call IDs, excess calls, and out-of-catalog
calls fail closed.

Provider/tool recursion is finite: at most eight model turns and 64 total calls
by default. Each provider turn is durably prepared before inference and its
normalized result is stored as an immutable artifact before any tool dispatch.
A prepared provider call without an observation is indeterminate. An observed
turn is reused after restart, so an approval pause can resume without paying
for or duplicating the provider call. A completed run has an immutable terminal
outcome and exact transcript hash. Nested immutable result values are converted
recursively to plain JSON only at the provider boundary.

Headless and MCP projections expose catalog, pending approvals, invocation
status/receipt, and exact approval. Read and control scopes remain distinct.
Approval requires the expected invocation SHA-256 and bounded expiry; it does
not execute the effect. The retained runner resumes it through the same
canonical dispatcher.

One explicit operation composition constructs the sealed registry, executor,
provider runner, and headless control together and validates their operation,
owner, workspace, and durable-store identities. This prevents product startup
code from accidentally composing a parallel broker, registry, or lifecycle.

Native CLI inference is additionally H2-governed and exact-child-contained.
The native CLI receives a strict `assistant_or_tool_calls_v1` response
protocol; its own syntax does not grant tool access.

## Decomposition

The implementation stays in direct, bounded modules rather than a tool
framework:

- `mediated_tool_contracts.py`: strict definitions, invocations, approvals,
  receipts, and bounds;
- `mediated_tool_registry.py`: explicit sealed registry and role-visible
  catalog;
- `mediated_tool_builtin.py`: bounded first-party repository tools and
  invocation construction;
- `mediated_tool_execution.py`: H1/H2/H3 dispatch and durable effect receipts;
- `model_tool_contracts.py`: provider-neutral schemas and requested calls;
- `mediated_model_tools.py`: finite durable provider turns and restart
  behavior;
- `mediated_tool_control.py`: headless-safe status and approval authority;
- `mediated_self_build.py`: explicit H4 status and candidate preparation;
- `mediated_harness_composition.py`: one operation-scoped composition root.

No reflection-based dispatch, dynamic imports, decorator discovery, hidden
global registries, `eval`, shell execution, or second resource scheduler is
introduced.

## Qualification

The final broad gate passed with 1,487 tests, 6 expected skips, and 399
subtests. Real CPU-only `codex-cli 0.150.1` qualifications covered file hash,
repository search/range read, and self-build candidate preparation. The
self-build run completed four provider turns and three calls, paused for exact
approval, reused the observed turn, sealed and reloaded one H4 candidate, and
left source unchanged. H1 routing, H2 leases/fences, H3 hash-chain events,
immutable artifacts, exact native child containment, and tell-all logs were
observed. Final broker and containment counts were zero. Evidence is in:

- `docs/qualification/2026-08-28-mediated-tools-codex-cli.json`
- `docs/qualification/2026-08-28-mediated-repository-read-tools-codex-cli.json`
- `docs/qualification/2026-08-28-mediated-self-build-codex-cli.json`

The superseding release gate built generation
`AgentRocko-0.1.0-20260828-092152`, independently relocated it on the first
attempt, proved the new exports/tools and lean direct runtime, and promoted its
1,241,180,160-byte rootfs with SHA-256
`A23556EC463B478A2016974A1152809FC5CD057E01DFD0A607525F629BC53518`.
The prior qualified generation remains recoverable. Release evidence is in
`docs/qualification/2026-08-28-mediated-self-build-portable-release.json`.

## Consequences

Tool growth now happens by adding reviewed definitions/handlers to one catalog
rather than by giving providers raw filesystem, shell, network, or service
access. Effectful tools can pause for a user decision and resume without
duplicate inference or duplicate effects. Provider-specific parsing can evolve
independently without changing authority semantics.

## 2026-08-31 repository-tool extension

The default read-only catalog now also includes content-free
`repository.manifest`. The shared walker caps total directory entries before
sorting, excludes hidden/VCS/dependency/venv/cache trees by default, rejects
symlinks, Windows reparse points, and multi-link files, and revalidates exact
containment plus stable identity before every open. Aggregate manifest and
search projections remain below their 60-KiB result contracts.

`repository.search` version 1.1 adds only TQ's restricted `safe_regex_v1`
matcher to the existing tool. Literal mode remains the default and retains
Unicode casefold semantics while translating match positions back to original
text. Safe regex allows literals, dots, character classes, and boundary
anchors; it rejects repetition, grouping/lookaround, alternation, alphanumeric
escape aliases, nested/incomplete classes, malformed syntax, and unknown modes
before repository traversal. It caps each regex line at 64 KiB, checks a
nine-second elapsed deadline around each match, and checks cancellation on
every line. No index, parser, dispatcher, service, dependency, process, or
additional authority was introduced. The complete mediated-tool file passes
55 tests with clean targeted Ruff; the historical 2026-08-28 live
qualification remains evidence for literal version 1.0, not a claim that regex
version 1.1 was live-provider-qualified.

`repository.local_ref_audit` version 1.0 directly adapts TQ's useful
`system_local_ref_audit` behavior without importing its dispatcher. It uses the
same repository authority, selected skill, stable walker, receipt, artifact,
and cancellation plane. Its declared scope is exact href/src attributes, CSS
`url()` without escapes, and complete unescaped static-string fetch/import
forms in HTML/HTM, CSS, JS/MJS/CJS files. Unsupported or ambiguous syntax makes
coverage incomplete rather than inviting heuristic execution.

HTML entities and URL percent escapes are normalized before containment;
query/fragment material is removed before projection. Absolute, drive, ADS,
reserved Windows-device, trailing-dot/space, traversal, link/reparse, unstable,
missing, and unsafe targets cannot bypass the workspace boundary. File, depth,
byte, reference, token, path, missing-row, and exact 60-KiB canonical-result
limits are explicit. The accepted gate is 63 tests plus clean targeted Ruff.
No parser dependency, index, daemon, service, process, route, port, role, skill,
or additional authority was added.

The live candidate proves provider-authored isolated candidate preparation,
not qualification or promotion. Future claims must preserve that distinction
and require independent checks, review, and guardian authority before changing
an installed release.

## Extension: bounded multi-file plans and independent H2 compilation

The canonical catalog may now expose `repository.prepare_candidate_plan` when,
and only when, the composition is given an explicit reviewed qualification-
template catalog. One exact approval seals the full plan. The plan is bounded
to eight unique file changes, 32 KiB aggregate content, sixteen checks, and
32 KiB of template data. Nested arrays and closed objects are recursively
validated to fixed depth/item bounds.

The provider may specify reviewed check IDs and acyclic dependency edges. It
does not specify executables, argument vectors, resources, timeouts, evaluator,
reviewer, guardian, or promotion. `IndependentMediatedSelfBuildPlanCompiler`
revalidates the sealed candidate, plan, candidate tree, base tree, templates,
and requested dependencies, then constructs the exact H2 qualification graph
from host-owned templates. Any drift, unknown check, cycle, path collision, or
bound violation is rejected before execution.

Live CPU-only `codex-cli 0.150.1` qualification produced a two-file candidate,
ran two independently compiled H2 checks, received independent result-bound
review, completed guardian-only promotion with three health checks, resumed the
originating objective, and stopped the runtime cleanly. The provider had no
qualification, review, or guardian authority and never received a generic
shell. Final lease/process counts were zero. Evidence is
`docs/qualification/2026-08-28-mediated-self-build-plan-codex-cli.json`.

The superseding source gate reports 1,496 passed, 6 expected skips, and 399
subtests with Ruff clean. Generation
`AgentRocko-0.1.0-20260828-104735` independently relocated after normal no-UI
first-start resource configuration and is promoted with SHA-256
`4B3E25E311A314F976BD586308EE875C3142B5854CC2CB7E578A944CC5CC5890`.
Release evidence is
`docs/qualification/2026-08-28-mediated-self-build-plan-portable-release.json`.

This design preserves both standing rules: ordinary explicit data structures,
finite validation, and injected mappings satisfy **No fancy precarious voodoo
code**; concurrent dependency-ready H2 work and provider-turn reuse satisfy
**Speed is King**, while exact approval, hashes, fencing, independent review,
guardian separation, and durable tell-all logs preserve **Quality is God**.
