# Agent Rocko harness core closure

> Historical, scoped closure: the10/10 statement below covers the then-defined
> native core and21 selected TQ requirements. It does **not** close the full
> adapted TQ harness, general coding/assistant breadth, complete model-led
> self-install/resume or competitive superiority. Use the
> [master overview](../../../HARNESS-MASTER-OVERVIEW.md) and
> [current scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) for present scope/status.

Date: 2026-09-04

## Result

The reviewed Agent Rocko production harness core is now **10/10 complete for
its defined native architecture and 21 critical TQ semantic requirements**.
This is an engineering closure statement, not a claim that every retained TQ
name should execute or that AR has already beaten outside harnesses in a neutral
benchmark.

The critical ledger now contains:

- 19 production-composed or conditionally composed useful semantics;
- one intentional rejection: generic mutable `run_skill`;
- one intentional retirement: generic Git-worktree `workspace_branch`; and
- zero partial, missing, or implementation-only critical semantics.

The rejected and retired items have safer first-party replacements where their
useful behavior belongs. They are closed design decisions, not unresolved work.

## Gaps closed in this tranche

### Truthful fleet state

`inference_fleet_status.py` now identifies the global scheduler as the only
queue owner. H2 remains an immediate resource-admission authority and private
workers remain lifecycle/occupancy state. Queue pressure is derived only from
ready-but-unadmitted scheduler work; nonexistent broker/private queues are no
longer reported as missing dimensions.

### Managed workspace experiments

`workspace_experiments.py` and its unified application services now provide:

- explicit repository-relative selected paths only;
- bounded, content-addressed, restart-safe checkpoints;
- exact live and checkpoint-to-candidate comparisons;
- added, deleted, modified, and mode-changed truth;
- immutable promotion candidates;
- independent exact comparison-bound review; and
- no implicit apply or promotion.

Traversal, links/reparse points, special files, identity drift, oversize files,
oversize snapshots, tamper, and self-review fail closed.

### Reviewed Git publication

`git_publication_authority.py` composes the existing mediated Git runner into
normal production only when its prerequisites are real. An exact approved
workspace candidate becomes a publication draft; a different principal reviews
the immutable draft; and only then are exact commit, push, and remote-verify
tools available through ordinary mediated approval.

The model cannot supply executable, argv, repository root, branch, remote URL,
selected paths, commit contents, force flags, resources, or timeout at execution
time. Broad staging, deletes, filters, credential-bearing HTTPS URLs, drift, and
unreviewed state fail closed.

### Reviewed H5 skill routing

`PublishedSkillRouteAuthority` closes the former manual activation seam:

- only an active, independently published, H5-qualified prompt-only skill can
  be prepared;
- the route binds exact phase, role, skill, package hash, empty tool floor, and
  publication-review evidence;
- the preparer cannot approve the route;
- the decision is durable and reconstructed at startup;
- same-ID retries return the original immutable draft/review receipt instead of
  colliding on generated timestamps;
- a learned-artifact rollback automatically removes the assignment from the
  effective startup policy while preserving its audit record; and
- no generic `run_skill`, hot prompt mutation, donor prompt auto-routing, or
  unreviewed tool access was introduced.

The unified API and in-process mediated catalog expose
`skills.routes.read/manage`. Effects retain the existing exact approval path.
The live self-model reports recorded and effective reviewed routes without
including skill instructions.

### Low-context tool availability

No replacement was needed. AR already uses TQ's context-size ladder to disclose
bounded tool-schema pages, always retains `tool.catalog_page` and `tool.schema`,
promotes exact requested schemas on the following turn, and reserves final
answer capacity. Codex and Grok continue to own their native CLI tools and
native compaction; AR-owned/local/OpenAI-compatible routes use AR context,
checkpoint, compaction, and tool paging.

## Reconciled truth layers

- The required-tool ledger now reports 19 composed/conditional and two reviewed
  intentional exclusions.
- The full TQ behavior ledger was regenerated after workspace and publication
  composition: 59 records are composed/conditional, 290 remain explicit
  non-equivalents, and every one of 349 retained records still has one decision.
- The aggregate four-donor index was regenerated against the current application
  catalog and routing policy 2.1.0. Its previously stale application-service
  hash now passes closed verification.
- The generated API now contains 58 declared capabilities, including workspace,
  publication, and reviewed-skill-route read/manage surfaces.

The wider ledger intentionally stays honest. Connector accounts, mail/social
providers, advanced browser diagnostics, Media Buddy, uninstalled creator
packs, and exact donor prompt aliases are not relabeled as running merely to
raise a number.

## Validation

- 100 focused routing, application-service, API-contract, CLI, preservation,
  four-donor truth, and critical-ledger tests passed after integration.
- Six final published-skill route authority/service tests passed after the
  idempotent-retry correction.
- Targeted Python compilation and Ruff checks passed.
- The API contract and four-donor truth documents were deterministically
  regenerated.
- No model, GPU, optional engine, browser, UI, or clean-room portable build was
  used. No test process remained afterward.

## Rating boundary

| Scope | Rating | Meaning |
| --- | ---: | --- |
| AR production harness core | **10/10** | H0-H6 native authority spine, CEO/sub/worker routing, exact tools/effects, context, resources, recursion, self-build, H5-qualified skill activation, remote surfaces, and shutdown ownership are implemented for the defined core. |
| 21 critical TQ semantics | **10/10 resolved** | 19 useful behaviors composed/conditional; two unsafe/obsolete generic behaviors explicitly rejected/retired; zero unresolved critical gaps. |
| Exact full TQ alias/profile/tool parity | **not a target score** | 349 records remain individually truthful; donor aliases and prompts do not become production merely because preserved source exists. |
| Optional installed breadth | **separate work** | Connector and creator packs remain conditional until exact locks, dependencies, models, and runtime qualification exist. |
| Neutral superiority over competitors | **unproven** | A common equivalent-task benchmark is still required before claiming AR beats changing outside projects. |

This boundary honors **Speed is King, Quality is God**: the result closes useful
runtime gaps without duplicating TQ's registries, queues, environments, ports,
process owners, or unsafe generic execution surfaces.

## Live intelligence qualification addendum

The later live-provider and production-learning qualification is recorded in
`docs/qualification/2026-09-04-HARNESS-INTELLIGENCE-AND-PROVIDER-QUALIFICATION.md`.
It adds ordinary production-chat learning capture, repairs logical stream
sequencing across mediated provider turns, proves the 32k dynamic tool page and
schema-promotion path, and exercises Codex CLI, Grok CLI, OpenRouter Gemini, and
OpenRouter GPT through the native product. The neutral competitor-benchmark and
currently unavailable local CUDA-engine boundaries remain unchanged.
