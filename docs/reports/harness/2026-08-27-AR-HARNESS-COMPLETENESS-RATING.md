# Agent Rocko harness completeness rating

> Historical post-H2 rating. The maintained current rating is
> `docs/reports/harness/2026-08-28-AR-HARNESS-COMPLETENESS-RATING.md` after ADR 0019.

Date: 2026-08-27

Basis: current AR source and tests after ADR 0018, the TQ donor capability
inventory, the H0-H6 AR harness roadmap, and the narrowed competitor set. These
are engineering estimates of qualified product behavior, not percentages of
files copied or tests passing. A five-point uncertainty band is appropriate.

## Current ratings

| Question | Rating | Meaning |
| --- | ---: | --- |
| TQ harness behavior transferred into AR | **52%** | The central authority spine, real model-harness slice, canonical routing, and H2 global resource/scheduling foundation exist; much of TQ's agent/tool/context breadth still must be re-expressed through AR. |
| Progress toward beating the principal harnesses | **26% built; 0% proven superior** | AR now has stronger measurable resource and lifecycle foundations, but lacks equivalent end-user breadth and has not run the neutral common benchmark. |
| Complete planned Agent Rocko harness | **39%** | H0/H1 are substantially advanced and H2 is foundation-qualified; H3-H6 contain most remaining product breadth. |

## Why TQ transfer is about 52%

Transferred and qualified foundations include:

- ordinary chat versus explicitly started durable work on one canonical event
  and context path;
- typed operation, assignment, evidence, verification, independent review,
  completion, steering, cancellation, checkpoint, artifact, and logging
  authorities;
- restart/replay safeguards, execution leases, late-result rejection, and
  backend shutdown cancellation;
- strict system/role/authority/skill routing with progressive disclosure and
  exact route receipts;
- a read-only repository worker/reviewer composition;
- shared ingress streaming without another public port;
- optional OpenAI-compatible, Codex CLI, and Grok CLI execution adapters;
- retained-agent/mailbox primitives, component planning/state, and a bounded
  transactional component executor;
- one durable atomic global resource broker spanning machine resources,
  providers, quotas, processes, activities, and exclusive workspaces;
- dependency-ready, priority/fairness/critical-path scheduling, cooperative
  owner-routed preemption, system observation, and cold/warm concurrency
  evidence;
- globally resource-governed model, native-process, and TTS lifecycle seams.

Major TQ behavior not yet transferred or not yet complete in AR includes:

- the full managed-operation lifecycle breadth, fresh autonomous supervisor
  continuation, budgets, stagnation policy, repair waves, and detach/rejoin UX;
- durable recursive master/sub-orchestrators, addressable live agents, direct
  messaging, teams, goals, schedules, and passivation;
- TQ's broad tool catalog, permissions/profiles, lazy schemas, browser/computer
  capabilities, Git publication, and provider/fleet breadth;
- the unified workspace symbol/relationship graph and mature context,
  compaction, memory, fork, handoff, and restore system;
- the full durable recursive operation DAG and owner cancellation delivery on
  top of the new scheduler;
- strategy policies, committees, debate/search, trajectory evaluation, and
  qualified learned skills;
- productionized self-development under an independent guardian.

## Why competitive progress is about 26%

The narrowed principal competitors are Hermes Agent, pi, and Prime Agent;
OpenHands, OpenCode, goose, Cline, Aider, Agent Zero, Qwen Code, Continue, and
Open Interpreter remain important secondary idea donors.

AR already has promising advantages in strict durable authorities, exact
evidence/review attribution, one-ingress doctrine, optional-component planning,
portable Linux ownership, and one atomic globally fenced resource path with
measured cold/warm concurrency selection. It also intends to combine model,
coding, creator, media, and self-build work without duplicating runtimes.

It does not yet match the principal products in their strongest user-facing
areas: mature everyday agent UX, provider/tool breadth, recursive retained
agents, memory and skill ecosystems, remote/headless protocols, sandboxed
computer use, schedules, extensions, setup/doctor flows, repository editing,
or proven autonomous completion. Therefore architectural intent is not counted
as a win.

The measured-superiority rating remains **0%** until AR and the named harnesses
run equivalent tasks with controlled model, hardware, prompt, permissions, and
network conditions. The comparison must measure accepted-result quality,
latency, resources, cost, recovery, context retention, intervention, and policy
violations. Passing AR unit/integration tests proves AR's contracts, not that it
beats another harness.

## Why the full AR harness is about 39%

Approximate roadmap state:

| Horizon | Estimate | Current interpretation |
| --- | ---: | --- |
| H0 invariants and benchmark corpus | **60%** | Core invariants, H0-H2 golden behaviors, and CPU-only concurrency evidence exist; the broad common workload, answer-quality, and competitor corpus does not. |
| H1 canonical chat/model kernel | **78%** | Canonical events, context, chat, durable repository work, routing, provider adapters, restart, steering, cancellation, review, and live Codex chat exist. Real local-provider and credential-backed cross-provider operation evidence is deferred. |
| H2 global scheduler/resource broker | **85%** | The atomic durable broker, ready-frontier scheduler, quotas, fencing, preemption, native runner, observation, tuning, and CPU-only qualification exist. Served engine/build integration, owner cancellation delivery, containment, GPU evidence, and portable qualification remain. |
| H3 recursive agents/context/knowledge | **20%** | Retained handles, mailboxes, checkpoints, and basic projection exist; the active recursive agent graph, visibility model, passivation, full compaction/memory engine, and implementation graph do not. |
| H4 transactional self-building | **20%** | Candidate qualification and component transaction foundations exist; gap diagnosis, production effect drivers, immutable candidate assembly, independent guardian promotion, rollback, and objective resume are not complete. |
| H5 learning/policy selection | **10%** | Cold/warm concurrency selection now has a bounded measured policy, but no qualified trajectory replay, held-out learned-skill/policy promotion, or demonstrated semantic improvement loop exists. |
| H6 ecosystem/product surfaces | **15%** | Shared ingress and limited backend surfaces exist; broad CLI/SDK/RPC/ACP/MCP interoperability, complete setup/doctor/update workflows, and the unified harness UI are not built. |

The weighted product estimate is **about 39%**. The remaining 61% is not merely
polish: it contains the defining systems that would make AR globally scheduled,
durably recursive, self-aware, transactionally self-building, learned from
evidence, broadly interoperable, and measurably better.

## Immediate implication

The next highest-leverage harness work is H3's durable operation and retained-
agent graph: explicit dependencies, ownership, restart-safe continuation,
passivation, and owner cancellation delivery on top of ADR 0018. H3 must
consume the global broker and scheduler rather than create another queue or
resource authority. No competitive-win percentage should increase materially
without representative live product journeys and the common benchmark.
