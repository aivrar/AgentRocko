# Agent Rocko full non-UI codebase completeness audit

> Historical pre-campaign snapshot. The ordinary mediated-service, recursive
> tool-routing, unified-domain self-model, self-build chat-entry, static-cleanup,
> and verification findings are superseded by
> `docs/reports/harness/2026-08-29-AR-UNIFIED-HARNESS-COMPLETION-REPORT.md`.

Date: 2026-08-29

Status: audit complete; no implementation repair or visual UI work performed.

## Direct verdict

Agent Rocko is approximately **74% complete against the whole envisioned
non-UI product** described by the current directives, design concepts, mentor
plan, TQ research, donor inventories, pre-UI convergence requirements, and
accepted ADRs.

That number must not be confused with foundation completion. The unified Linux
distribution, contracts, authority model, resource control, durability,
shutdown, and critical harness architecture are much farther along than the
complete tools, skills, creator engines, optional installers, live learning,
and competitive evidence.

| Scope | Current assessment | Meaning |
| --- | ---: | --- |
| Unified non-UI platform foundation | **91%** | The one-distro, one-Python, one-ingress, durable-control foundation is real and qualified. |
| Critical TQ architectural transfer | **97%** | The important TQ orchestration semantics have been rebuilt under stronger singular AR authorities. |
| Complete TQ non-UI behavior breadth | **58%** | TQ's large everyday tool/profile/skill/provider/browser/catalog breadth has not been transferred in full. |
| Combined TQ-to-AR transfer | **82%** | Weighted view of critical semantics plus the still-incomplete breadth. |
| Planned AR harness, H0-H6 | **83%** | Strong H1-H4; H0 evidence, H5 live learning, and H6 ecosystem breadth remain material. |
| Production self-awareness, CEO fabric, and guarded self-build | **88%** | Production-composed and remotely accessible, but ordinary natural-language chat does not yet drive the complete approved tool/self-build journey. |
| Headless creator-suite transfer | **47%** | Common contracts and core control planes exist; most real Omni/TTS engine packs and advanced VME parity do not. |
| Competitive behavior structurally built | **81%** | Many researched ideas exist in stronger AR form. |
| Neutrally proven superior to Hermes, pi, Prime Agent, or peers | **0%** | No comparable common-task benchmark has run. |
| Whole envisioned non-UI Agent Rocko product | **74%** | Best single answer to "how far is AR completed?" with visual UI excluded. |

The lower all-inclusive ratings do not mean the code regressed from older
90-97% reports. Those reports measured narrower milestones, chiefly critical
harness transfer or an accepted local mechanism. This audit uses the wider
denominator requested now: all TQ behavior, all donor products, and all
non-visual research/concept obligations.

## Scope and evidence inspected

The audit covered:

- all governing root plans and directives, including
  `START-HERE-FULL-BUILD.md`, `CURRENT-USER-DIRECTIVES.md`,
  `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`, the mentor plan, deep-dive assessment,
  and the TQ-to-AR grand deep dive;
- all four donor inventories and the shared-dependency/merge plan;
- the complete TQ, TTS, Omni, and VME appendices, including route, profile,
  skill, tool, and test inventories;
- the current pre-UI convergence crosswalk and ADRs 0001-0040;
- current source, contracts, product catalogs, package/build scripts,
  qualification evidence, tests, and the production composition in
  `src/agent_rocko/cli.py`;
- the live TQ donor tree at
  `E:\linux\template\app\apps\TQ_Server` for current scale and organization;
- the current root-facing portable envelope and the newest qualified generated
  portable artifact.

No model was loaded, no GPU was touched, no donor distro was started, and no
UI work was begun.

## Current code and qualification health

### What passed

- Full suite: **1,718 passed, 6 skipped, 399 subtests passed in 325.72 s**.
- Python compilation: all audited Python under `src/agent_rocko`, `packaging`,
  and `engines` compiled successfully.
- Latest portable generation:
  `build/portable/AgentRocko-0.1.0-20260829-061857`.
- Latest rootfs: **1,248,235,520 bytes**, SHA-256
  `F983749C52B601632D3DDEE0B2425A53D0EFAC30AC00007A69756E8CD06A2789`.
- Portable runtime: direct PGO/LTO CPython **3.14.7**, no venv, no user site,
  no build toolchain, and no donor runtime dependency.
- Fresh portable: two real starts, 38 discovered capabilities, 38 generated
  OpenAPI paths, authenticated access, 16 concurrent health requests, SSE,
  resumed verified artifact ranges, VME persistence/CAS behavior, clean native
  and legacy shutdown, idempotent stop, no checked port, and no owned-process
  survivor.
- Lean first boot: only the two-package core lock (`PyYAML` and `setuptools`)
  is installed by default. Heavy inference and creator graphs remain optional.
- No `venv` or `.venv` exists in the maintained source workspace outside
  ignored build output.
- No `shell=True`, `os.system`, runtime `exec`, or runtime Python `eval` path
  was found in maintained AR production source. Subprocess use is explicit
  argv-based.

### Static debt

Whole-repository Ruff reports **43 E402 import-order findings**, all in:

- `engines/tts_server/server/tts_api_server.py`;
- `engines/tts_server/server/tts_worker.py`.

These are known transplanted TTS-module findings, not newly introduced
failures. They do mean the complete repository is not lint-clean even though
the maintained changed-product scope passes.

The source-mode product doctor returns `warn`, not `fail`. Its warnings are
expected on the Windows development interpreter: Python 3.13.11 and
setuptools 80.10.2 differ from the qualified installed Linux target, Python
3.14.7 and setuptools 80.9.0. The independently relocated installed product
doctor passed in the portable evidence.

## What AR has now

### One actual distribution and dependency authority

AR is one Ubuntu 24.04-based Linux distribution with one direct AR-owned
CPython 3.14.7. It is not four donor distributions stacked together. It has no
default venv. Compatible Python packages, native libraries, wheel/source
caches, model blobs, artifacts, and media are intended to be shared. A narrow
compatibility environment remains allowed only after a reproduced conflict and
its own bounded lifecycle proof.

The product exposes one stable public ingress at `127.0.0.1:10190`. Private
workers use supervised internal listeners only where a process boundary is
actually required. The VME Windows build remains excluded.

### Singular control and data plane

The source now contains one application-service registry with **38 typed
capabilities**, generated OpenAPI, a hashed schema manifest, scoped remote
credentials, replay fencing, quotas, SSE, a standard-library reference client,
and consistent direct/remote service invocation.

The fresh lean boot proved **15 required capabilities ready**. The remaining
declared capabilities truthfully report absent, stopped, blocked, or deferred
when their optional runtime is not installed. Therefore "38 discovered" does
not mean "38 heavy capabilities fully executable on first boot."

AR also has:

- normalized operations, events, errors, jobs, immutable artifacts, byte
  ranges, lineage, retention, and revision-checked job documents;
- one H2 global resource broker for CPU, RAM, GPU/VRAM, processes, I/O,
  provider quotas, leases, fencing, admission, backpressure, cancellation,
  cleanup, and protected control capacity;
- durable private-worker registration, port reservation, readiness, restart
  adoption, quarantine, process identity, and exact cleanup;
- coordinated whole-distro shutdown with durable receipts and zero-survivor
  proof;
- bounded tell-all operation logging plus safe content-free observability;
- native Windows guardian recovery, replacement, rollback, crash monitoring,
  and safe mode without adding a second Python or public port.

### Harness and master/sub-orchestrator system

The production composition now instantiates:

- one persistent master capsule, `rocko`;
- bounded sub-orchestrators, workers, and independent reviewers;
- durable teams, goals, schedules, visibility grants, mailboxes, direct
  messages, and capsule chat;
- a durable agent graph and operation DAGs with dependency-ready concurrency;
- H1 provider routing, H2 resource admission, H3 supervision, cancellation,
  restart reconciliation, detach/reattach, steering, passivation, and history;
- direct Codex CLI and Grok CLI adapters plus OpenAI-compatible model routes;
- generated implementation/capability self-models and bounded historical
  recall;
- guarded self-build assessment, proposal, approval, sealed candidate
  preparation, independent qualification, review, readiness, guardian
  promotion, rollback, and recovery boundaries.

This is a substantial improvement over TQ's split legacy `agent/` authority
and newer `tq_kernel`/`tq_runtime`/`tq_coding` authority. AR has one event and
identity model, one resource broker, one operation graph family, one evidence
chain, and one promotion boundary.

## Comparison with current TQ

The inspected TQ donor contains **1,122 Python files**, including 118 Python
files under `agent`, 42 under `tools`, 20 under `tq_kernel`, 21 under
`tq_runtime`, 101 under `tq_coding`, 35 under `tq_eval`, and 686 Python test
files. Its maintained inventory records:

- 282 registered tool decorators;
- 59 role/profile documents;
- 33 curated JSON skills and 17 native skill packages;
- 569 deterministic first-party test files and 105 opt-in live/UI test files;
- broad browser, web, canvas, connectors, workspace, Git, model-fleet,
  creator-suite, strategy, memory, evaluation, training, and telemetry
  surfaces.

AR's current canonical routing policy has **10 roles, 11 skills, and 10 phase
routes**. Its always-present mediated provider tool registry has only three
repository inspection tools: file hash, bounded range read, and bounded
literal search. Reviewed candidate commands, self-build tools, publication,
web, browser, computer, creator, and other backend tools can be explicitly
registered through sealed authorities, but the normal production capsule-chat
path does not yet compose the full catalog.

That is the principal reason the critical TQ transfer can honestly be 97%
while complete TQ breadth is only 58%:

| TQ behavior family | AR status |
| --- | --- |
| Durable chat, operations, events, recovery | Implemented, generally stronger and singular. |
| Worker/reviewer separation and receipts | Implemented and production-composed. |
| Codex/Grok/OpenAI-compatible providers | Implemented; Codex has bounded live proof, Grok lacks current end-to-end proof. |
| Global resource control | Implemented beyond TQ's local queues; real mixed GPU proof remains deferred. |
| Recursive agents, mailboxes, schedules | Implemented; schedules enqueue work but do not run a hidden resident arbitrary executor. |
| Context checkpoints and historical recall | Implemented with bounded lexical/FTS recall; high-scale semantic memory is not proven. |
| Transactional self-building | Implemented more safely than TQ; ordinary chat does not yet drive the entire transaction automatically. |
| Git publication and reviewed commands | Implemented behind exact review and approval. |
| Full tool catalog | Partial; architecture exists, broad production bindings do not. |
| Full profiles and donor skills | Partial; canonical policy and skill-package authority exist, donor breadth is not imported/qualified. |
| Browser/computer/connector everyday execution | Contract seams exist; normal production breadth is missing. |
| Strategy zoo, committees, debate, ToT/speculation | General DAG primitives exist; complete high-level behaviors and live proof are not transferred. |
| Live learning/PRM/LoRA | Safe evaluation machinery exists; real semantic promotion and ordinary-runtime use are absent. |
| Local engine fleet breadth | Catalog/resource architecture exists; optional vLLM/llama.cpp forks are not all installable/qualified. |

## Harness research and H0-H6 completeness

The narrowed primary harnesses remain Hermes Agent, pi, and Prime Agent.
OpenHands, Cline, Aider, goose, OpenCode, Agent Zero, Qwen Code, Continue, Open
Interpreter, and `eleurent/rl-agents` remain secondary idea/research donors.
Codex and Grok are model/CLI execution routes, not competing harnesses.

| Horizon | Rating | Audit finding |
| --- | ---: | --- |
| H0 invariants and neutral benchmark corpus | **72%** | Invariants and deterministic fixtures are strong; common answer-quality, product, and competitor corpora are absent. |
| H1 canonical chat/model/routing | **90%** | Durable chat, routing receipts, roles/skills, native CLI, streaming, and model services exist; provider/fleet/tool breadth is incomplete. |
| H2 global resources and scheduling | **94%** | One persistent broker and dependency-ready scheduler are production-composed; mixed real creator/model/GPU and cost-quality evidence is absent. |
| H3 recursive agents/context/history | **92%** | Master/sub fabric, DAGs, schedules, mailboxes, compaction primitives, FTS history, and recovery exist; resident assignment execution, high-scale semantic memory, and physical capsule isolation remain. |
| H4 transactional self-building | **93% mechanism / 82% user journey** | Candidate, qualification, review, guardian, replacement, rollback, and recovery are real. Natural-language missing-feature-to-approved-promotion-to-resumed-objective is not one normal end-to-end path. |
| H5 benchmarked learning | **58%** | Leakage-safe statistical and rollback machinery passes a controlled fixture. No real skill/routing/context/model policy is promoted and consumed in ordinary work. |
| H6 ecosystem/product surfaces | **78%** | Portable distro, MCP/ACP modules, API/client, remote identity contracts, skill packages, optional lifecycle, diagnostics, and guardian exist; live protocol, tool, node, and donor breadth is incomplete. |

The planned AR harness is therefore **83% complete**, excluding visual UI but
including the research obligations that make it more than a durable skeleton.

## Self-awareness and self-building assessment

AR is operationally self-aware, not conscious. It can inspect and expose:

- declared product/build/dependency/capability truth;
- live capability and resource observations;
- implementation paths and hashes;
- master/sub capsule, operation, schedule, mailbox, history, qualification,
  candidate, and guardian state;
- exact separation between source candidate, qualified artifact, installed
  generation, and guardian-owned promotion.

The production `implementation.read`, `history.read`, `orchestrators.read`,
`orchestrators.manage`, `orchestrators.chat`, and `self_build.manage` services
close the former problem where these were only disconnected libraries.

Remaining limitations:

1. Ordinary Rocko chat does not autonomously translate arbitrary user intent
   into the mediated tools or complete self-build service workflow.
2. Recursive operation workers do not all use the general mediated-tool turn
   runner by default.
3. Schedule dispatch produces durable assignments but intentionally does not
   guess executable behavior from text.
4. No real semantic skill or routing/context/model policy has completed
   promotion and ordinary-runtime consumption.
5. High-scale semantic history, physical capsule process/container isolation,
   live Grok/Codex repair journeys, and long soak remain unproven.

These justify **88%** for the current production self-awareness/CEO/self-build
system, not 100%.

## Creator-suite completeness

### ComfyUI: approximately 70%

AR has typed workflow validation, discovery, durable submission, status,
events, cancellation, output import, private lifecycle, H1/H2 ownership,
restart adoption, and shutdown. It does not yet have a qualified installed
Comfy pack and real portable workflow/output/perceptual-cleanup proof.

### Omni: approximately 30%

The twelve-family catalog and weight-free placement analysis are present. Of
the twelve families:

- 1 is marked `verified` (`minimax_music3`);
- 2 are `contract_mapped` (`ace_step`, `audio_lab`);
- 9 are `deferred`.

Distinct single-device, standalone sharding, component placement, staged
execution, replicas, and CPU offload remain represented correctly, but broad
runtime adapters and qualified optional installs are absent.

### TTS: approximately 45%

AR has the donor gateway code, typed manage/synthesize/transcribe services,
voice consent fields, long-text jobs, chunk rerun, captions/timing,
verification, artifacts, worker lifecycle, and global-resource seams. The
optional catalog contains 21 TTS-related entries, but all remain
`pending_ar_qualification`. Individual shared-Python compatibility, install,
live synthesis/perceptual quality, and portable proof are not complete.

### VME: approximately 50%

AR owns core media-bin, project, track, clip, transition, optimistic revision,
preview, history, artifact-reference, and shared FFmpeg render/finishing
semantics. It does not copy the Windows build. Advanced donor
effects/animation/composition, complete render parity, the 46 orchestrator
tools, and much of the donor's 159-route/51-recipe breadth remain untransferred.
Some donor routes are intentionally replaced by unified AR services and should
not be copied one-for-one.

### Shared finished media: approximately 70%

CPU-first typed FFmpeg/FFprobe processing, cancellation, recovery, technical
validation, manifests, and common artifact publication are real. Multi-segment
composition, two-pass mastering, stabilization, perceptual review, learned
enhancement, and optimized remote binary delivery remain.

The combined headless creator-suite transfer is approximately **47%**.

## Pre-UI convergence areas

| Area | Rating | Principal remaining work |
| --- | ---: | --- |
| 1. Typed services and catalog | **95%** | More optional implementations must become dynamically ready. |
| 2. Authenticated remote ingress | **90%** | Installed non-loopback TLS, richer compatibility adapters, and measured large transfer paths. |
| 3. Operations/jobs/events/artifacts | **90%** | Donor-specific projections and optimized binary data plane. |
| 4. Private workers and shutdown | **92%** | Apply the proven lifecycle to every remaining engine and mixed workload. |
| 5. Creator transfers | **47%** | Most real engine packs and advanced creator behavior. |
| 6. Observability backend | **70%** | Context/memory, training, governance/incident/update, and evaluation/regression collectors. |
| 7. Optional install/update/repair/remove | **48%** | Catalog has 32 offers, but only vLLM target metadata and the exact Codex target are marked qualified; only Codex has a production native lifecycle driver. |
| 8. OpenAPI/schema/reference client | **90%** | Final binary transport, broader examples, and every installed major capability proven remotely. |
| 9. Whole-product qualification | **66%** | Mixed workloads, TLS-in-rootfs, GPU profiles, real optional packs, perceptual quality, soak, and competitor runs. |

## Material audit issues

### 1. Root-facing release envelope is older than the newest source

The repository-root `artifact-manifest.json` and `linux/rootfs.tar.gz` identify
the older 2026-08-28 envelope:

- rootfs bytes: **1,241,681,920**;
- SHA-256:
  `47B4A4ECF86B26EE6304893AAF1729295B56C2EA1467E3B78E801226241E6CF4`.

The newest qualified source is in generated portable
`AgentRocko-0.1.0-20260829-061857`, not the root-facing envelope. A user taking
the apparent root release would not receive the newest production
self-awareness/CEO composition. Promotion must be a deliberate guardian-safe
release action; this audit did not perform it.

### 2. Version-control baseline is not release-safe

`git status --porcelain` contains **489 entries**: **85 modified** and **401
untracked**, against a single old baseline commit from 2026-08-22. Most of the
current product is therefore not represented by a clean committed baseline.
Tests can pass in this state, but review, reproducibility, rollback,
self-building diffs, and release provenance are harder to trust. This is a
release-governance issue, not a current runtime test failure.

### 3. Local build output is large

The ignored `build/` tree is about **20.1 GB**, including roughly 15.0 GB of
portable generations and 5.0 GB of qualification output. This does not bloat
the 1.25 GB portable runtime and is not shipped as product state, but it is
workspace cleanup debt. Deletion was not authorized by this audit.

### 4. Documentation contains superseded ratings

The dated transfer ledger, H2-H6 reports, old rootfs statements, and appended
new-chat checkpoints preserve useful evidence but use different denominators
and historical states. The current source/report plus fresh qualification must
remain authoritative. A future documentation consolidation should retain
history while presenting one current status matrix first.

### 5. Capability declarations are ahead of execution breadth

The catalog is intentionally truthful about dynamic availability, but readers
can still misread "38 capabilities," "32 optional offers," or an engine catalog
row as proof of installed execution. Current first-boot evidence proves 15
required capabilities ready; heavy capability readiness remains per-pack.

## Highest-value non-UI work remaining

In dependency order:

1. Establish a clean, reviewable source/release baseline and deliberately
   promote the newest qualified portable generation when authorized.
2. Make ordinary Rocko/capsule chat use the canonical mediated-tool runner and
   explicit self-build services without weakening approval, role, skill, H2,
   H3, or guardian boundaries.
3. Transfer and qualify the high-value TQ everyday tools, profiles, native
   skills, provider routes, workspace/Git/browser/computer integrations, and
   creator bindings through that one path; do not copy all 282 tools blindly.
4. Implement real optional lifecycle drivers and exact locks for the selected
   llama.cpp forks, Grok CLI, ComfyUI, Omni, and TTS packs while preserving one
   shared Python whenever compatibility is proven.
5. Complete real Comfy, Omni, TTS, VME, and mixed creator journeys with output,
   quality, cancellation, restart, resource, and cleanup evidence.
6. Finish the four unavailable observability feed families and operational
   governance backends before their later dashboards.
7. Promote and consume at least one real learned skill or routing/context
   policy through held-out evaluation, canary, rollback, and historical
   failure replay.
8. When the user releases the occupied GPUs, run the bounded model/GPU,
   heterogeneous placement, mixed-load, and performance gates.
9. Run neutral same-model/same-task comparisons before making any claim that
   AR beats Hermes, pi, Prime Agent, or another harness.

## Final conclusion

AR is no longer merely a foundation skeleton. It is a qualified portable Linux
backend with a strong singular control architecture, production master/sub
orchestration, self-awareness, guarded self-building, one Python, one ingress,
and complete shutdown. Those are the difficult structural parts, and they are
real.

It is not yet the complete Agent Rocko product envisioned by the research. The
largest remaining work is breadth and proof: ordinary tool-using agent
behavior, donor skills/profiles/providers, real optional engine installation,
creator execution parity, live learned behavior, mixed-resource qualification,
and neutral competitive evidence. With UI excluded, **74% complete overall**
is the most defensible current single figure.
