# Señor Sol retirement handoff: complete Agent Rocko succession brief

Date: 2026-09-04

Status: authoritative end-of-session handoff for the next primary Agent Rocko
builder

## Copyable directive for the successor

> Work only in `E:\AgentRocko`. First read `START-HERE-FULL-BUILD.md`
> completely, then read `CURRENT-USER-DIRECTIVES.md` completely, then read
> `docs/reports/history/2026-09-04-SENOR-SOL-RETIREMENT-HANDOFF.md` completely. Treat the latest
> user request as highest authority, followed by current directives, current
> source and tests, the latest qualification records, accepted ADRs, and then
> older plans/audits. Preserve the dirty tree and all user work. Do not reset,
> clean, restore, overwrite, or commit broadly. Do not use TQ to build Agent
> Rocko; TQ and the other three applications are read-only behavior donors.
> Never create a persistent goal unless the user explicitly asks. Do not start
> implementation during orientation unless the user also says to continue.
> Give the user a concise comprehension report first. Continue later work in
> bounded dependency-ready slices under the rules “Speed is King, Quality is
> God,” “No fancy precarious voodoo code,” and “No spinning out.” Track every
> process you start and reap it. Never start expensive downloads, builds,
> models, GPUs, or optional components implicitly. The immediate technical
> checkpoint is the separately qualified stock llama.cpp CUDA runtime and the
> source-only self-build timestamp/UI-truth repairs recorded on 2026-09-04.
> Do not begin Buun, Rotor, or Prism fork work until the user reviews that
> checkpoint and tells you to proceed.

## 1. The mission in one coherent description

Agent Rocko is a new, unified, portable Linux AI product. It is not four old
applications stacked together, not a menu that launches four donor distros,
and not TQ with three applications appended to it. It is one new product built
from the best proven behavior of four donors:

1. TQ Server: agent harness, orchestration, models, tools, skills, profiles,
   browser/research, evidence, and remote-provider behavior.
2. TTS Server: speech synthesis, voice management, transcription, audio
   editing, job recovery, and its extensive engine-specific controls.
3. Omni Studio, including ComfyUI: image, video, audio, multimodal generation,
   Comfy workflows, placement, private workers, models, and creator controls.
4. Video Maker Editor: project, timeline, media, effects, beat analysis,
   production, rendering, captions, and editor behavior. Its separate Windows
   product and packaging are excluded from AR.

Those behaviors are flattened behind singular AR authorities: one product
identity, one direct Python, one dependency graph where compatibility permits,
one resource broker, one operation/job language, one artifact store, one model
and component authority, one settings authority, one API, one logging plane,
one native UI, and one complete Stop.

The result is intended to be all of the following at once:

- an excellent general assistant, coding agent, research agent, browser and
  authorized web-automation agent;
- the strongest practical local-first master/sub-orchestrator harness;
- a server other applications and independent clients can use without going
  through Rocko's chat UI;
- a unified creator suite for speech, images, video, music/audio, Comfy
  workflows, media processing, and video editing;
- a self-aware and safely self-building product that can identify a missing
  feature, create an isolated candidate, qualify and review it, let the native
  guardian promote it, recover or roll back, and resume the user's work;
- a learning system that turns evidence into qualified policies and skills
  without allowing unreviewed self-grading or arbitrary learned code; and
- a beautiful, calm, progressively disclosed desktop application whose full
  depth remains discoverable without overwhelming a new user.

The ambition is to beat the best open-source harnesses, but never claim victory
from feature count or rhetoric. “Best” must eventually be demonstrated by
current, neutral, equivalent-task measurements covering accepted quality,
speed, cost, resource efficiency, durability, recovery, and usability.

## 2. Non-negotiable user rules

### 2.1 Speed is King, Quality is God

Speed means the shortest time to a correct, accepted, reviewable result. It
does not mean skipping validation, racing the machine into swap, running every
test repeatedly, or declaring failure-prone work fast. Quality includes exact
scope, identity, evidence, resource cleanup, recovery, and maintainability.

Apply this rule concretely:

- Search exact paths and symbols with `rg`; do not repeatedly rescan the whole
  repository.
- Use focused adaptation tests after a change. Run a broad suite only at a
  meaningful integration boundary, and do not rerun a donor's established
  tests merely to prove the donor to itself again.
- Run independent dependency-ready work concurrently only when resource
  observations say it safely fits.
- Protect interactive chat, cancellation, monitoring, shutdown, and recovery
  capacity from background work.
- Measure latency and resource cost with accepted quality. A rejected answer,
  skipped review, contention collapse, or orphan process is not speed.
- Reconsider any operation that is expanding into an unbounded campaign. The
  user has twice had costly overengineering runs and does not want a third.

### 2.2 No fancy precarious voodoo code

Prefer ordinary explicit engineering:

- typed, versioned inputs and outputs;
- exact IDs, hashes, revisions, ownership, and closed state machines;
- small declared dispatch tables and dependency rules;
- bounded bytes, rows, depth, time, retries, processes, and concurrency;
- fail-closed ambiguity with a useful error and durable evidence;
- one owner for each state or lifecycle concern; and
- direct, readable code that another engineer can repair.

Do not use task-string inference, regex guessing of intent, monkeypatch-based
production behavior, dynamic code injection, reflection-heavy route discovery,
shell-string tricks, silent retries, hidden fallback success, prompt-only
security, duplicated queues, global mutable singletons, or provider-specific
hacks that merely make one test pass.

### 2.3 Never create a goal unless the user explicitly asks

This is a permanent correction after an accidental nineteen-hour goal run.
“Take it to 10/10,” “finish it,” or “do not stop” does not authorize creating a
platform persistent goal. No goal was created in the latest work.

### 2.4 Do not spin out or overengineer

Keep the requested boundary. Do not turn one port into a platform redesign,
one UI check into a mobile-device matrix, one portable source change into an
automatic clean-room CPython rebuild, or one engine check into an all-engine
benchmark. If the exact requested outcome is complete, stop at the user-facing
decision boundary.

### 2.5 Preserve the dirty tree

The repository is intentionally very dirty because most of the AR build exists
as uncommitted or untracked work. At the handoff snapshot, branch `main` pointed
to `21029d893297a40304d740491f077c8edd74dacb`; `git status` reported hundreds
of entries. This is not an invitation to clean it. Never run `git reset
--hard`, broad checkout/restore, broad clean, or overwrite unrelated files.

Three tracked service-registry files currently appear deleted as part of the
new application-service architecture:

- `config/foundation/service-registry.json`
- `contracts/foundation/service-registry.schema.json`
- `tests/foundation/test_service_registry.py`

Do not restore them from Git merely because status says deleted. Inspect the
current registry/application-service replacement before touching that seam.

### 2.6 Donors are trusted evidence, not running product dependencies

The donors have undergone extensive development and testing. Trust that work
enough to port it intelligently; test the adaptation into AR, not the donor
from scratch. Never write to a donor tree, mutate its VHDX, revive its public
port, inherit its venv/Python, or make it an AR lifecycle owner. Dirty donor
worktrees may contain valuable newer behavior; inspect and freeze exact useful
files/hashes rather than dismissing them solely because Git is dirty.

### 2.7 One Python; no silent venv

The product runtime is one direct AR-owned CPython 3.14.7 at
`/usr/local/bin/python3.14`. It has no default venv and no donor-specific
Python. Compatible TTS, Omni, Comfy, VME, harness, and utility libraries share
the direct dependency graph and common model/artifact storage.

A narrow compatibility environment is allowed only after a reproducible exact
dependency conflict proves sharing impossible. It must be optional, explicitly
reviewed, visible to the user, lifecycle-owned, and never created silently.
The strong preference is to avoid one.

### 2.8 Keep the lean base; make expensive breadth optional

vLLM, all llama.cpp variants, Codex and Grok CLIs, browsers, ComfyUI, Omni
families, TTS engines, creator models, and heavyweight enhancement packs are
optional components. First run must show their build/download/storage/hardware
and license impact, let the user choose, and never start expensive work
automatically. If everything is installed, compatible dependencies and model
blobs must remain shared rather than copied per feature.

Startup may check whether CLI/engine updates exist and show that fact. It must
not silently replace executables or begin a long build. Installation, update,
repair, and removal are explicit, observable, cancellable transactions.

### 2.9 Resource ownership is mandatory

The project previously suffered a fatal machine-pressure incident involving
`vmmem` and near-total CPU use. Every launched process must have an exact
owner, handle/PID, bounds, listener lease, resource reservation where
appropriate, and unconditional cleanup. Never use broad `pgrep -f` patterns
that can match themselves or unrelated work. Never kill all WSL or unrelated
GPU work to clean up one AR test.

Observe CPU, RAM, swap, GPU memory, process trees, ports, workers, leases, and
cgroup membership. When a test ends, verify the exact process and listener are
gone and GPU memory has been released. Whole-product Stop must close admission,
cancel/finish owned work, stop private workers, and leave zero registered or
cgroup survivors.

### 2.10 Comprehensive tell-all logs, without secrets or payload bloat

Every operation should emit sufficient structured evidence to reconstruct its
planning, identities, routing, resource admission, execution, results,
failures, cancellation, recovery, and cleanup. The canonical Linux log is:

- `/var/log/agent-rocko/operations.jsonl`
- lock: `/var/log/agent-rocko/operations.lock`
- rotations: `/var/log/agent-rocko/operations.*.jsonl.gz`

`src/agent_rocko/operation_debug_log.py` and ADR 0013 own this contract.
Credentials, prompts/private content where prohibited, and binary bodies must
be redacted or represented by bounded metadata and hashes. Logging itself is
bounded and must not become a resource trap.

### 2.11 Everything important discussed becomes durable documentation

Record new user rules, architecture decisions, discovered truth, and verified
checkpoints in maintained files. Prefer evergreen ADRs/config/evidence over a
new dated report for ordinary progress. Dated reports are appropriate for a
major audit, release, qualification, incident, or this succession handoff.

### 2.12 UI changes require real native visual verification

UI work is now authorized and largely implemented. Before a substantial new
UI redesign, tell the user what UI work is about to happen. Preserve every
useful donor control and parameter, but reorganize it for clarity; never make
the interface simple by deleting, truncating, or silently hiding capability.

Use Playwright against the actual Agent Rocko WebView2 product, not an external
Chrome surrogate. Test inputs, dropdown values, spinner bounds, emitted
variables, routing, stale-state protection, cancellation, rapid clicks, rapid
tab switching, focus, layout, and cleanup. Desktop and smaller desktop windows
matter; phone/mobile is not a product target and must not become another
overengineering campaign.

### 2.13 Local-product threat model, but keep correctness boundaries

The user intends a local personal application, not an Internet-facing hostile
service. Do not spend the project on enterprise or public-cloud security
ceremony. Still retain exact identity, authorization, origin/CSRF controls,
secret redaction, bounded parsing, private-worker isolation, and fail-closed
mutation because these also prevent local mistakes and cross-component
corruption.

### 2.14 Never fake evidence

Do not invent component URLs, hashes, SBOMs, licenses, model results,
compatibility, benchmark wins, installability, or “10/10” labels. Cataloged,
source-preserved, installable, installed, loaded, available, qualified, and
weighted/perceptually proven are different states.

## 3. Product architecture the successor must hold in mind

### 3.1 Portable host and Linux product

The visible application root is `E:\AgentRocko`. `AgentRocko.exe` is the
stable native Windows guardian and `AgentRockoRuntime.exe` is the replaceable
host. They launch the one Linux product distro `linbox-Agent_Rocko` and its
WebView2 UI. This native guardian does not make AR a Windows application in the
donor-VME sense; the application runtime and dependency graph are Linux.

Canonical Linux paths:

- installed Python: `/usr/local/bin/python3.14`
- installed AR source: `/usr/local/share/agent-rocko/source`
- product state: `/var/lib/agent-rocko`
- optional components: `/var/lib/agent-rocko/components`
- cache/models: `/var/cache/agent-rocko`
- runtime leases/state: `/run/agent-rocko`
- operation logs: `/var/log/agent-rocko`

Windows guardian state is under `E:\AgentRocko\guardian-state`; retained
immutable generations and rollback envelopes are under
`E:\AgentRocko\build\portable`.

The latest fully promoted portable generation is
`build/portable/AgentRocko-0.1.0-20260901-084735`. Its rootfs is
1,282,662,400 bytes with SHA-256
`3658C0F45C104AC3754CEB3BA78FBC1DCF8197230EC99D54F7A1DE685904D003`.
It was relocated, guardian-promoted, launched normally, and stopped cleanly.
Current source contains later 2026-09-04 changes and is therefore newer than
that portable generation.

Do not perform a full clean-room rebuild just because source changed. Rebuild
when a stable release milestone, base/Python/system/dependency change, or an
explicit user decision requires it. The next rebuild is meaningful because it
must eventually carry the latest self-build/UI truth fix and any deliberately
accepted CUDA packaging changes, but it is still a user/release boundary, not
an automatic post-edit ritual.

### 3.2 One ingress and one API

AR owns one stable application ingress at `127.0.0.1:10190`. The current
default is loopback-only. When remote access is deliberately configured, the
same authenticated capability API is the external surface. Donor ports 10090,
9300/8300, 9200/8200, 8188+, 8764, and model-worker ports are not separate
public products.

Internal AR code should call typed application-service functions directly when
in the same process and when that preserves the same contract. Separate
processes such as llama.cpp, Comfy, TTS engines, Omni workers, browsers, or
renderers use managed private loopback transports because process isolation
and native APIs are valuable. External clients—including another Codex
session—can call the same authorized AR capability surface without using
Rocko's harness or GUI.

Private listeners are leased, authenticated/fenced, and lifecycle-owned. They
are implementation details, not user-facing API sprawl. Large artifacts use
the shared content-addressed store and ranged delivery instead of being copied
through JSON/base64.

### 3.3 The H0-H6 harness spine

The architecture has one connected harness rather than TQ's overlapping
generations:

- H0: immutable contracts, events, identities, evidence, and common benchmark
  corpus.
- H1: model/provider routing, roles, skills, tools, durable turns, streaming,
  context, cancellation, and artifacts.
- H2: the single global resource broker and ready-frontier scheduler for CPU,
  RAM, GPU, provider, process, and concurrency admission.
- H3: durable recursive capsule and operation graphs, workers, verifiers,
  reviewers, mailboxes, schedules, context checkpoints, history, passivation,
  steering, and recovery.
- H4: transactional self-building in isolated candidates with qualification,
  independent review, guardian handoff, promotion/rollback, and resume.
- H5: benchmarked learning, historical failure replay, held-out evaluation,
  canaries, qualified learned artifacts, activation, and rollback.
- H6: unified application services, generated API, native UI, optional
  components, remote clients, creator suite, portability, and product shutdown.

The defined native production harness core and its 21 critical TQ semantics
were closed at 10/10 on 2026-09-04: 19 are composed or conditionally composed,
generic mutable `run_skill` is intentionally rejected, and generic mutable
Git-worktree `workspace_branch` is intentionally retired in favor of immutable
workspace experiments. This is not exact execution parity for every TQ alias
and not neutral proof of superiority.

### 3.4 Master Rocko, sub-orchestrators, and workers

The user is root authority. Master/CEO Rocko is the persistent top-level
orchestrator, not an omniscient security root. It interprets the user's broad
intent, creates bounded contracts, delegates, protects global budgets,
reconciles results, and keeps the user oriented.

The user or Master Rocko may create/start sub-orchestrators while another build
is running. A sub-orchestrator is a durable, directly addressable capsule with
its own identity, purpose, role, skills, provider policy, context, conversation,
mailbox, workspace, Canvas, operations, schedules, artifacts, budgets,
permissions, visibility, and recovery state. It may create workers or further
sub-orchestrators only within delegated authority.

A worker is different: it receives one bounded workload and returns evidence.
Verification and review are separately routed roles. An idle sub-orchestrator
should passivate into durable state rather than keep a model or process alive.

User-started and master-started capsules use the same durable graph. Discovery,
health visibility, content access, messaging, delegation, budget control,
lifecycle control, and archive/export are independent grants. Sharing a GPU,
model, artifact, or project never implies sharing an entire private history.

Concurrent logical work is allowed; active execution remains bounded by H2.
Heavy assignments that do not fit are queued or throttled. The design supports
scoped restart and durable continuation, but do not overclaim fully qualified
physical per-capsule containers or master-restart-while-independent-child-
processes-continue for every route; logical/durable isolation is much further
along than universal physical isolation.

Primary modules include:

- `agent_graph_contracts.py`, `durable_agent_graph.py`
- `durable_operation_graph.py`, `recursive_operation_supervisor.py`
- `orchestrator_fabric.py`, `orchestrator_application_services.py`
- `durable_schedule_dispatcher.py`, `schedule_dispatch_service.py`
- `retained_agent_authority.py`, `context_checkpoint.py`
- `historical_archive.py`, `conversation_authority.py`
- `global_resource_broker.py`, `global_work_scheduler.py`

### 3.5 Context, compaction, and dynamic tool visibility

AR distinguishes provider-native harnesses from AR-owned model routes:

- Codex CLI and Grok CLI retain their own native sessions, tools, and native
  compaction. AR wraps them with outer identity, authorization, durable events,
  resource/cost observation, cancellation, and result evidence; it does not
  inject a competing AR tool protocol inside them.
- Local models and OpenAI-compatible/AR-owned routes use AR's canonical context
  authority, compaction, final-answer reservation, role/skill tool floors, and
  dynamic tool paging.

At a 32K context, the live AR route had 58 eligible tools but advertised 16 at
a time, always retaining catalog/schema discovery. A model used two catalog
pages, requested an exact schema, received that tool on the next turn, called
it, and returned a final answer with 2,048 tokens reserved. Logical event
sequences are renumbered across multi-turn provider calls even when each
provider request restarts its local sequence.

Compaction changes only the bounded model-facing projection. It must never
erase canonical events, durable operation state, reviewed memory, exact tool
call/result groups, or required middle constraints. Restore uses checkpoint
plus verified tail. Do not build another paging or compaction system; extend
the existing authorities.

### 3.6 Self-awareness and self-building

“Self-aware” means operationally aware, not conscious. AR reconciles:

- the exact build, source, schemas, locks, and guardian identity;
- application capabilities and their source/tests/dependencies/models;
- installed, available, disabled, blocked, degraded, unqualified, obsolete,
  and update states;
- agents, operations, workspaces, processes, listeners, leases, GPUs, models,
  artifacts, and resource ownership;
- qualification, review, benchmarks, evidence, failures, and rollback state;
  and
- relevant plans, user decisions, history, and prior repairs.

`implementation_graph.py` provides bounded source/symbol/import/call and
capability indexing. `production_self_model.py`, `implementation_graph.py`,
`historical_archive.py`, application-service truth, component state, resource
observations, and guardian state feed the production self-model.

The guarded self-build sequence is:

1. Decide whether a capability is truly missing rather than disabled,
   uninstalled, unqualified, misconfigured, degraded, or unauthorized.
2. Record an exact gap assessment and acceptance/non-goal contract.
3. Propose a bounded, hash-bound change set.
4. Obtain explicit approval.
5. Prepare a sealed isolated candidate without mutating the active product.
6. Run bounded static/product qualification.
7. Obtain independent evidence and review.
8. Produce exact manifest, lock/SBOM/migration/health/rollback evidence.
9. Create a path-free handoff for the host portable builder and native
   guardian.
10. Promote outside the replaceable Python process, verify the new build,
    recover/roll back if needed, then resume the original durable objective.

Never let the running Python rewrite or replace itself in process. Source
changes, a candidate, a qualified portable, and an installed promoted build
are distinct states.

### 3.7 Learning and experience replay

AR separates historical recall, a playbook candidate, and a qualified skill.
Production chat records bounded content-free trajectories only after durable
success. It does not grade itself: ordinary capture records acceptance as not
observed and quality as zero until independent/user evidence exists.

H5 supports immutable trajectories, frozen paired held-out tests,
quality-before-speed gates, exact sign tests, historical failure replay,
shadow candidates, named canaries, activation, and rollback. Reviewed
prompt-only Agent Skill routes can become effective on the next harness start;
rollback removes their effective assignment while retaining audit evidence.
Do not add automatic arbitrary code/skill promotion or self-reward loops.

`eleurent/rl-agents` influenced the offline deterministic DAG/budget/planning
simulator only. It is research input, not a runtime dependency or an
end-user agent harness.

### 3.8 Artifacts, media, creators, and VME

One content-addressed artifact identity connects generated/imported media,
Canvas, Media Library, creator results, transcripts, and VME projects. Do not
create parallel donor output stores or browser base64 histories.

Media should be available, subject to permissions and renderer support, in:

1. the owning orchestrator's Canvas;
2. the global Media Library/player/lineage view; and
3. the Linux VME project/editor.

Canvas can represent images, audio, video, captions, waveforms, code, diffs,
tables, logs, structured data, documents, operations, projects, artifacts, and
bounded interactive webpages. Browser sessions have explicit identity,
permissions, evidence, and cleanup; arbitrary iframes are not the browser
authority.

VME's editor can detach into another window while using the same AR origin,
project identity, canonical revision, media, and render operation. Closing a
view does not cancel the job. The separate Windows VME product remains out of
scope.

### 3.9 Native UI information architecture

Current source has 53 concrete routes and nine semantic themes. The stable
task-first navigation is:

- Start: Welcome, Home, Chat, Work
- Create: Create, Media, Projects
- System: Models, Operations, API, Settings

Chat has Conversation, Canvas, Process, Team, Context, Artifacts, Evidence, and
Manage for the selected master/sub-orchestrator. Work owns cross-orchestrator
active work, hierarchy, workers, schedules, inbox, and history. Models owns
library/install/load/loaded/routes/capacity/engines/playground. Create owns
speech, visual, audio, finish, and workflows. Projects owns the integrated and
detachable VME. Settings unifies all donor settings instead of providing four
settings applications.

Welcome is dismissible and restorable. The interface uses progressive
disclosure: quiet summary, contextual detail, inspector, dedicated workspace,
and detachable view all retain the same stable identity. Donor names are
provenance, not top-level application boundaries.

The front end is first-party HTML/CSS/JavaScript served by AR. It deliberately
has no frontend framework, Node product runtime, UI daemon, second Python, or
second public port. A shared read coordinator caps active reads, coalesces
duplicate reads, suspends hidden views, aborts stale work, and owns media,
object URL, timer, stream, and detached-view cleanup.

Playwright qualification must attach to the native WebView2. Use
`tests/browser/launch_native_ui_profile.ps1` to launch a chosen test profile
with the temporary CDP endpoint, then the focused scripts under
`tests/browser/`. Do not open Chrome and call that the product.

### 3.10 Browser choices and fallbacks

AR is intended to preserve browser options. The standard `browser` extra owns
Playwright. `browser-camoufox` is the separate Camoufox/BrowserForge fallback
pack. Runtime `auto` tries Camoufox then Playwright; either remains explicitly
selectable. The portable browser pack still requires exact component
qualification. Development-host Playwright evidence is not the same as a
published portable browser component.

## 4. The four donor locations and what to take from them

All donor paths are outside the AR workspace and are read-only unless the user
explicitly changes scope.

### 4.1 TQ Server

- Source root: `E:\linux\template\app\apps\TQ_Server`
- Donor distro: `linbox-TQ_Server`
- Historical public port: 10090
- Primary inventory: `E:\AgentRocko\01-TQ_Server.md`
- Complete appendices:
  - `appendices/TQ-COMPLETE.md`
  - `appendices/TQ-HTTP-COMPLETE.md`
  - `appendices/TQ-PROFILE-FLOORS.md`
  - `appendices/TQ-TESTS.md`
- AR transfer analysis:
  - `docs/research/design/TQ-TO-AGENT-ROCKO-HARNESS-GRAND-DEEP-DIVE.md`
  - `config/product/harness-library/`
  - `config/product/harness-library/full-behavior-semantic-dispositions.json`
  - `config/product/harness-library/required-tool-semantic-dispositions.json`
  - `docs/reports/harness/2026-09-04-AR-HARNESS-10-OF-10-CLOSURE.md`
  - `docs/qualification/2026-09-04-HARNESS-INTELLIGENCE-AND-PROVIDER-QUALIFICATION.md`

TQ supplies proven orchestration, worker/verifier/reviewer roles, model fleets,
native CLIs, profiles, skills, tools, connectors, browser/research, workspace
intelligence, context/history, evidence, evaluation, and experimental learning.
Port its useful semantics through AR's singular authorities. Do not copy its
two overlapping harness generations, fragmented compaction, local resource
pools, duplicate schedulers/pollers, unsafe generic execution, or old ports.

TQ is no longer used to build AR. It is the local donor baseline, not an
outside competitor.

TQ's unimplemented side-work dashboards are at
`E:\linux\template\app\apps\TQ_Server\isolated_side_work`:

- `context_memory_observatory`
- `evaluation_regression_lab`
- `incident_command_center`
- `model_meter_dashboard`
- `model_training_dashboard`
- `operations_governance_console`
- `tq_dashboard_control_panel_ideas.md`

They are design/evidence donors for Operations > Observe, Evaluate, Training,
Respond, Govern, and Investigate. Fixture or prototype data must remain
labelled as such until bound to real AR authorities.

### 4.2 TTS Server

- Source root: `E:\tts_server`
- Donor distro: `linbox-TTS_Server`
- Historical gateway/bridge ports: 8300/9300
- UI source: `E:\tts_server\server\static`
- Primary inventory: `E:\AgentRocko\02-tts_server.md`
- Complete appendix: `appendices/TTS-COMPLETE.md`
- Current transfer truth:
  - `config/product/tts-engine-lock-status.json`
  - `config/product/donor-source/tts-backend/`
  - `config/product/donor-source/tts-skills/`
  - `docs/foundation/headless-tts-application-services.md`
  - `docs/reports/creative/2026-09-04-AR-CREATIVE-DONOR-AUDIT-REMEDIATION.md`

Preserve the full engine-specific request vocabulary, voices/reference/consent,
multi-speaker and ordered reference audio, long-form chunks, Whisper
verification, post-processing, captions/delivery, formats, seeds, jobs,
reruns, recovery, archives, audio editing, workers, load/scale/unload, and
failure behavior. Do not restore its venv, public services, filesystem output
authority, or browser base64 history.

The donor has 19 synthesis engine families plus Whisper. AR currently has one
installable auxiliary `tts.whisper` Base pack; the 19 synthesis engines remain
independently optional pending exact sources/models/dependencies/licenses/SBOM
and representative qualification.

### 4.3 Omni Studio and ComfyUI

- Source root: `E:\linux\template\app\apps\Omni_Studio`
- Donor distro: `linbox-Omni_Studio`
- Historical ports: bridge 9200, gateway 8200, Comfy 8188+, workers 8201+
- UI source: `E:\linux\template\app\apps\Omni_Studio\server\static`
- Primary inventory: `E:\AgentRocko\04-Omni_Studio.md`
- Complete appendix: `appendices/OMNI-COMPLETE.md`
- Current transfer truth:
  - `config/product/omni-engines.json`
  - `config/product/omni-source-transfer.json`
  - `config/product/omni-comfy-lock-inventory.json`
  - `config/product/comfy-custom-node-payload.json`
  - `config/product/donor-source/omni-backend/`
  - `config/product/donor-source/omni-skills/`
  - `engines/omni/` and `engines/comfy/preserved/`
  - `docs/foundation/generic-omni-private-workers.md`
  - `docs/foundation/headless-comfyui-workflows.md`
  - `docs/foundation/headless-omni-engine-catalog-and-placement.md`

Preserve all twelve engine-family distinctions, Comfy workflow analysis before
execution, nodes/models/readiness, saved workflows, exact inputs/outputs,
private worker lifecycle, stable GPU placement, ACE-Step, Audio Lab, MiniMax,
MOSS, LoRAs, sampler/solver/guidance/reference controls, candidate ranking,
CLAP evidence where real, cancellation, recovery, and common CAS output.

The preserved 13 Omni bridge node files are inert donor evidence. Four still
target the retired donor port/token design. Do not “fix” them with a port
replacement; activation requires scoped AR credentials and typed artifact
staging. Comfy core/shared Python and Omni optional packs still lack complete
published installation evidence.

### 4.4 Video Maker Editor

- Canonical behavior/source root: `E:\video-maker-editor`
- Donor distro identity: `linbox-video-maker-editor`
- Primary inventory: `E:\AgentRocko\03-video-maker-editor.md`
- Complete appendix: `appendices/VME-COMPLETE.md`
- AR-preserved donor files:
  - `config/product/donor-source/vme-backend/`
  - `config/product/donor-source/vme-ai-prompts/`
  - `audiogen/`, `src/audiogen/`, `vme_core/`, `src/vme_core/`
- Current AR authorities:
  - `src/agent_rocko/vme_*`
  - `config/product/vme-optional-dependencies.json`
  - `config/product/vme-ffmpeg-runtime-lock.json`
  - `docs/foundation/headless-vme-project-and-timeline.md`

The following related Windows-specific roots are not AR donors and must not be
ported into the Linux product:

- `E:\video-maker-editor-windows` — Windows build/launcher system
- `E:\video-maker-editor-portable-test` — personal installed Windows product
- `E:\video-maker-editor-data` — Windows/source-run user data
- `E:\video-maker-editor-portable-backups` — Windows promotion backups

Take the useful project/timeline/media/effects/production/render/beat/caption
behavior, exact schemas, and tested algorithms. Exclude the separate Windows
launcher, packaged Python, update system, host paths, and user installation.
User projects/content are not donor source to copy silently.

AR has strong VME project/timeline/render compiler coverage, 51 audio styles,
many bounded FFmpeg effects, artifact-native beat/transcription/media flow, and
the guided/detachable editor. FFmpeg/FFprobe and direct Python MIDI roots are
qualified; the FluidR3Mono SoundFont pack is installable. FluidSynth itself
remains the one unresolved native dependency for 15 MIDI recipes.

### 4.5 Linbox template

- Template root: `E:\linux\template`
- Child application roots: `E:\linux\template\app\apps`
- Pattern record:
  `docs/reports/runtime/2026-08-27-LINBOX-CHILD-TEMPLATE-BUILD-PATTERN.md`

Use the launcher/rootfs pattern as engineering lineage. AR owns its fresh
rootfs and must not inherit a donor disk. All donor WSL distros were stopped at
this handoff.

## 5. Outside harnesses Agent Rocko intends to beat

The narrowed principal competitive set is:

1. Hermes Agent — `NousResearch/hermes-agent`
2. pi — `earendil-works/pi`, with documented lineage from `badlogic/pi-mono`
3. Prime Agent — `PrimeIntellect-ai/prime-agent`

Secondary idea/workflow donors include OpenHands, OpenCode, goose, Cline,
Aider, Agent Zero, Qwen Code, Continue, Open Interpreter, Codex CLI, Gemini
CLI, and OpenClaw. `eleurent/rl-agents` is a planning/search/budget-policy
research source, not a competing end-user harness.

The architectural advantage AR is pursuing is the union of:

- fast tool-using interactive work;
- provider-neutral and native-CLI routes;
- durable master/sub/worker/reviewer orchestration;
- singular global resource control and work-conserving concurrency;
- exact context/compaction/tool paging;
- content-addressed artifacts and evidence;
- restart-safe schedules, mailboxes, operations, and history;
- transactional self-building with external guardian rollback;
- benchmarked learned skills/policies rather than uncontrolled self-training;
- full local creator-suite integration; and
- one remote-capable API and one humane native UI.

The common benchmark still needs equivalent tasks, same repository/input and
resource/cost budgets, quality review, time to accepted completion, tool and
provider calls, CPU/RAM/GPU, recovery, cancellation, contamination, and
repeatability. Neutral superiority remains unproven and must stay labelled so.

## 6. Current verified state at retirement

### 6.1 Process and machine state

Agent Rocko is stopped. There is no AgentRocko/AgentRockoRuntime process, no
AR WebView2 debug listener, no listener on 10190, 9229, 18500, or 18563, and no
`llama-server` left from qualification. `linbox-Agent_Rocko` and every donor
WSL distro were stopped at the final check. The RTX 3090 used by the latest
test returned to 0 MiB. Unrelated GPU work was not killed.

To inspect guardian state without accidentally launching another product
instance, use `AgentRocko.exe --guardian-status`. Generic `--help` or
`--status` are forwarded product arguments and are not safe read-only probes.
For native UI work, the normal launch is `AgentRocko.exe --gui`; the bounded
test helper is `tests/browser/launch_native_ui_profile.ps1`.

### 6.2 Portable and Python state

- Visible promoted generation: `AgentRocko-0.1.0-20260901-084735`
- Direct product Python: CPython 3.14.7
- Default venv: none
- Product public ingress: one, port 10190
- Build toolchain at rest in qualified rootfs: absent
- Current source: newer than the promoted portable

`README.md` still contains some older portable-baseline prose near its top.
When it conflicts, use the 2026-09-01 promoted release checkpoint in
`START-HERE-FULL-BUILD.md` and
`docs/qualification/2026-09-01-post-ui-visible-portable-launch-stop.json`.

### 6.3 Harness state

Current source has:

- the single H0-H6 production authority spine;
- durable master Rocko and sub-orchestrator composition;
- worker/verifier/reviewer execution and independent review;
- resource-governed recursive operation graphs and schedules;
- native Codex and Grok CLI routing;
- OpenRouter/OpenAI-compatible routing;
- MCP-mediated tools and application-service tools;
- durable conversations, checkpoints, history, mailboxes, and exact recall;
- final-answer reservation and context-sized tool paging;
- self-awareness, self-build candidate/review/handoff authorities;
- content-free production learning capture and reviewed prompt-skill routes;
- remote API projections and full-product shutdown.

The 21 critical TQ semantic ledger has zero unresolved decisions. The larger
349-record TQ behavior ledger remains intentionally honest: 59 records were
composed/conditional at the 2026-09-04 closure and 290 were explicit
non-equivalents, including retained evidence, superseded aliases, rejected
unsafe behavior, and optional/uninstalled breadth. This is not a defect count
and must not be relabelled to inflate parity.

Live native-product provider work passed with Codex CLI, Grok CLI, OpenRouter
Gemini 2.5 Flash Lite, and OpenRouter GPT-4.1 mini. Codex/Grok versions observed
on 2026-09-04 were 0.153.2 and 1.0.13; those are temporally mutable and startup
checks should report updates rather than assuming these remain latest.
OpenRouter credentials are stored through AR's secret-safe credential
authority. Never print, copy into source, place in evidence, or expose their
value; route only by the existing bounded reference.

### 6.4 UI state

All 53 declared AR routes have concrete renderers. Nine themes exist. The
current source UI gate passed 225/225. Native WebView2 qualification covered
all routes, themes, representative typed controls, keyboard/focus behavior,
rapid navigation churn, actual History recall, Model Hub truth, provider chats,
role execution, Qwen lifecycle, and a VME media/editor flow without unexpected
browser diagnostics.

This does not make every optional engine usable. The UI correctly presents
unavailable/blocked/degraded readiness where TTS, Omni, Comfy, browser, or
other optional packs are absent. An unavailable truthful control is not a UI
failure. An enabled control that drops fields, targets no production service,
or bypasses exact review is a failure.

### 6.5 Creative state

The creative control plane, APIs, artifact convergence, jobs, resources,
private worker lifecycle, native skill routes, and UI organization are deeply
integrated. Current truthful physical boundaries remain:

- TTS: one qualified installable Whisper Base auxiliary; 19 synthesis engines
  still require independent exact component qualification.
- Omni/Comfy: twelve family identities and substantial source/control transfer;
  no complete generally published Comfy/Omni installation pack yet. MiniMax
  Music 3 has representative weighted evidence but not a complete portable
  weight/license/SBOM manifest.
- VME: FFmpeg/FFprobe, direct MIDI Python roots, SoundFont pack, project,
  timeline, render compiler, effects, audio and media flows are strong;
  FluidSynth native closure remains outstanding for MIDI rendering.
- Browser: Playwright/Camoufox design and development evidence exist; portable
  browser payload qualification remains separate.

The side-auditor files are useful snapshots, not instructions and not current
truth after remediation. Always pair them with
`docs/reports/creative/2026-09-04-AR-CREATIVE-DONOR-AUDIT-REMEDIATION.md`.

### 6.6 Model and inference state

The CPU-only stock llama.cpp b10621 component remains a qualified optional
choice for users without a GPU. The exact shared test model is:

- repository: `bartowski/Qwen3.8-27B-GGUF`
- revision: `f0eec4a4bb4975114a030d048952d83c0a53c034`
- file: `Qwen3.8-27B-Q4_K_M.gguf`
- size: 17,772,537,440 bytes
- SHA-256:
  `e103abf9d914d1d7b2f2592f055f2759a71195c350a01c135f71aaae86bca52b`
- retained Linux cache path:
  `/var/cache/agent-rocko/inference/vllm/huggingface/hub/models--bartowski--Qwen3.8-27B-GGUF/snapshots/f0eec4a4bb4975114a030d048952d83c0a53c034/Qwen3.8-27B-Q4_K_M.gguf`

A previous UI run exposed that the CPU stock preset incorrectly accepted GPU
placement. The launch and UI contracts now reject GPU UUIDs, VRAM reservations,
nonzero/all GPU layers, and tensor split for that CPU component. A narrow
persisted-state migration repairs only stopped, hash-consistent legacy stock
routes with proof of prior release.

### 6.7 Latest stock CUDA result

The final completed engineering milestone was a separate local
`inference.llama-cpp.stock-cuda` runtime built from upstream llama.cpp b10621,
commit `c1d0e7a004015f23bc0233470b747b596f29b264`.

Key facts:

- Release build with CUDA and CUDA flash attention, Ampere architecture 86,
  shared libraries, native-host tuning off, and two-job compile cap.
- Runtime installed under
  `/var/lib/agent-rocko/components/runtime/components/inference.llama-cpp.stock-cuda/bin`.
- Thirteen regular files, 833,908,672 bytes, `$ORIGIN` runtime lookup, and no
  unresolved dynamic libraries after the temporary compiler/CUDA toolchain was
  purged.
- CPU stock component remained separate and untouched.
- The RTX 3090 loaded the exact 27B Q4 model with all layers offloaded, peaked
  at 16,893 MiB, and returned visible `CUDA` to the exact request.
- Measured generation was 35.61 tokens/second; private listener 18563 and the
  test process closed, and the assigned GPU returned to 0 MiB.
- Temporary source/build cache was deleted. The exact recipe and file hashes
  make it reproducible.

This is a qualified local runtime, not a published/installable portable catalog
artifact. Upstream b10621 did not provide the needed Linux CUDA binary archive,
and no fake artifact URL was introduced. The recipe remains in QA artifacts,
not in a falsely completed global component lock.

Authoritative files:

- `docs/reports/ui/2026-09-04-AR-STOCK-CUDA-AND-SELF-BUILD-UI-QUALIFICATION.md`
- `artifacts/qa/llama-cpp-cuda/stock-cuda-build-recipe.json`
- `artifacts/qa/llama-cpp-cuda/stock-cuda-qualification.json`

### 6.8 Latest self-awareness/self-build UI finding

The native UI displayed Python 3.14.7, no venv, harness enabled, 27 capsules,
six unified domains, and self-build available. It refreshed/searched the
implementation graph, assessed the stock-CUDA capability gap, and created a
proposal.

Preparation correctly failed because JavaScript rounded an approximately
1.7e18 nanosecond `proposed_at_ns` JSON number beyond
`Number.MAX_SAFE_INTEGER`, changing the proposal hash. This was a real product
bug, not a reason to weaken hash validation.

Current source fixes it by serializing new hash-critical nanosecond timestamps
as exact decimal strings, accepting exact string or legacy positive integer at
preparation, hashing the received representation, and converting only after
the hash comparison. The UI implementation-integrity display is also now
truthful when its graph has generation zero and provides an explicit refresh.

Changed files:

- `src/agent_rocko/production_self_build.py`
- `src/agent_rocko/ui/governance-client.js`
- `src/agent_rocko/ui/governance-workspaces.js`
- `tests/foundation/test_orchestrator_fabric.py`
- `tests/ui/governance-client.test.mjs`
- `tests/ui/governance-workspaces.test.mjs`
- `tests/browser/qualify_native_self_awareness.py`

Focused status:

- affected JavaScript governance tests: 11/11 passed;
- focused full self-build Python regression: passed;
- Python compile checks: passed.

The installed/promoted UI predates this source fix. Therefore the latest pass
did not complete prepare, qualification, independent review, or guardian
handoff through the live UI. No `self-build-candidate.json` exists, and the
intended global recipe path
`config/product/inference-build-recipes/llama-cpp-stock-cuda-b10621.json` was
not fabricated manually. `self-build-candidate-awareness.png` is only a
screenshot, not proof of a successful candidate.

The correct next proof is to carry the fix into a deliberate new portable
generation, then rerun the native UI assessment/propose/prepare/qualify/review/
handoff flow. Do not use request interception, installed-source mutation, or a
test-only monkeypatch to make the old live build pass.

## 7. Reference router: what to read and what each source means

### 7.1 Always-read orientation and governing intent

- `START-HERE-FULL-BUILD.md` — append-only full-build bootstrap, authority
  order, historical and superseding checkpoints, document router, startup
  procedure, and current release/UI milestones. Read completely; later
  checkpoints supersede older “not started” statements.
- `CURRENT-USER-DIRECTIVES.md` — append-only verbatim-derived user corrections
  and implementation checkpoints. It is large but highest local documentary
  authority. Later dated sections supersede earlier sections.
- `docs/reports/history/2026-09-04-SENOR-SOL-RETIREMENT-HANDOFF.md` — this final reconciled
  succession state and exact next boundary.
- `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` — complete product philosophy: self-model,
  distro/Python/API architecture, guardian/recovery, master/sub-orchestrators,
  scheduling, competitors, media/model substrate, UI, compaction, persistent
  recall, learned skills, and performance doctrine.
- `docs/research/design/AGENT-ROCKO-MENTOR-ASSESSMENT-AND-BUILD-PLAN.md` — original architecture
  assessment, sequencing, model-team proposal, and mentor lessons; useful but
  older implementation statements are superseded.
- `docs/research/design/TQ-TO-AGENT-ROCKO-HARNESS-GRAND-DEEP-DIVE.md` — detailed TQ generations,
  strengths/defects, competitor analysis, self-awareness inventory, self-build
  transaction, H0-H6 roadmap, benchmark program, and direct-port appendices.
- `05-SHARED-DEPENDENCIES-AND-MERGE.md` — dependency conflicts, storage/model
  sharing, port convergence, GPU/resource direction, and merge non-goals.
- `docs/research/design/DEEP-DIVE-ASSESSMENT.md` — earlier GPU/process/discovery/portability risks;
  validate mutable facts against current code.

### 7.2 Donor inventories and exact surface catalogs

- `01-TQ_Server.md` — source/runtime/harness/API/profile/skill/tool/model
  inventory.
- `02-tts_server.md` — engines, routes, request fields, jobs, voices, models,
  dependencies, and portability constraints.
- `03-video-maker-editor.md` — project/timeline/render/effects/orchestrator
  surface and its Windows-product separation.
- `04-Omni_Studio.md` — routes, workers, Comfy, models, requests, placement,
  setup, and runtime behavior.
- `appendices/TQ-COMPLETE.md` — every TQ agent module/profile/skill/tool map.
- `appendices/TQ-HTTP-COMPLETE.md` — every TQ registered HTTP path.
- `appendices/TQ-PROFILE-FLOORS.md` — all retained TQ profile floors.
- `appendices/TQ-TESTS.md` — first-party TQ test inventory.
- `appendices/TTS-COMPLETE.md` — every TTS route/request/engine/CLI surface.
- `appendices/OMNI-COMPLETE.md` — every Omni route/request/worker/Comfy surface.
- `appendices/VME-COMPLETE.md` — every VME route/tool/recipe/schema surface.
- `appendices/LIVE-VHDX.md` — historical live donor runtime/model inventory;
  evidence only, never permission to inherit the disks.

### 7.3 Accepted architecture decisions

All accepted ADRs are under `docs/decisions/`. Read the exact owner ADR before
changing a subsystem. The range maps as follows:

- 0001–0009: isolation, contracts, generation-aware connections, bounded
  workspaces, candidate improvement, repository slice, shared ingress, and TTS
  exact-instance lifecycle.
- 0010–0018: AR Linux identity/ingress, GPU placement, VME persistence,
  tell-all logging, optional components/transactions, model harness/routing,
  and global resource scheduling.
- 0019–0027: recursive agents/context/history, self-build, benchmarked
  learning, ecosystem operations, native component lifecycle, mediated tools,
  native guardian, reviewed commands, and crash-safe schedules.
- 0028–0040: frontend-neutral application services, authenticated one-port
  ingress, product state/artifacts/jobs, private workers/shutdown, Comfy/Omni,
  finished media, TTS, VME, observability, lean components, generated API, and
  headless portable qualification.
- 0041–0047: unified mediated application tools, VME audio, one direct creator
  Python graph, VME/Omni source transfer, shared creative artifacts, and pre-UI
  closure.
- 0048–0057: unified UI shell, information architecture, first-party client,
  product-state projection, settings, Canvas, browser state/keyed workspaces,
  orchestrator conversation/work, Operations, and behavior-proven product tool
  transfer.

Important slice-specific foundation documents live under `docs/foundation/`,
including:

- `model-harness-golden-behaviors.md`
- `lean-optional-components.md`
- `unified-mediated-application-services.md`
- `remote-ingress-operations.md`
- `private-worker-lifecycle-and-shutdown.md`
- `content-free-observability-and-resources.md`
- `product-state-media-and-documents.md`
- `headless-tts-application-services.md`
- `generic-omni-private-workers.md`
- `headless-comfyui-workflows.md`
- `headless-omni-engine-catalog-and-placement.md`
- `headless-vme-project-and-timeline.md`
- `shared-cpu-first-finished-media.md`
- `bounded-product-browser-control.md`
- `principal-scoped-artifact-curation.md`
- `pre-ui-convergence-requirements.md`
- `pre-ui-headless-integration-and-qualification.md`
- `protocol-stdio-and-context-checkpoint-composition-2026-08-31.md`
- `tts-runtime-content-hardening-2026-08-31.md`
- `omni-comfy-static-lock-evidence-2026-08-30.md`
- `vllm-runtime-root-lock-2026-08-31.md`

### 7.4 UI design, donor UI, and qualification references

- `docs/reports/history/2026-08-31-AR-UI-DISCUSSION-COMPACTION-HANDOFF.md` — most complete record of
  the user's UI intent, progressive disclosure, donor control preservation,
  Canvas/Media/VME behavior, navigation, resource and spam-resistance rules.
- `docs/reports/ui/2026-08-29-AR-FOUR-DISTRO-UI-INTEGRATION-BLUEPRINT.md` — ownership and exact
  control-transfer architecture.
- `docs/reports/ui/2026-08-29-AR-UI-THEME-VISUALIZATION-RESEARCH-AND-DIRECTION.md` — theme and
  visual direction.
- `docs/migrations/2026-08-29-TQ-UI-DONOR-AUDIT.md`
- `docs/migrations/2026-08-29-TTS-UI-DONOR-AUDIT.md`
- `docs/migrations/2026-08-29-OMNI-UI-DONOR-AUDIT.md`
- `docs/migrations/2026-08-29-VME-UI-DONOR-AUDIT.md`
- `docs/migrations/2026-09-01-AR-FULL-UI-INTEGRATION-AND-QUALIFICATION.md` —
  current integrated UI truth and accepted limits.
- `docs/qualification/2026-09-01-full-unified-ui-live.json` — full served UI
  replay evidence.
- `docs/qualification/2026-09-03-native-live-ui-qualification.md` — first broad
  actual native WebView2/provider/model/creative/UI pass.
- `docs/qualification/2026-09-04-native-full-ui-side-audit-final.json` and
  related 2026-09-04 PNG/JSON files — latest native shell and advisory replay
  evidence.

### 7.5 Latest authoritative reports

- `docs/reports/harness/2026-09-04-AR-HARNESS-10-OF-10-CLOSURE.md` — defined production harness core
  closure and honest rating boundary.
- `docs/qualification/2026-09-04-HARNESS-INTELLIGENCE-AND-PROVIDER-QUALIFICATION.md`
  — live Codex/Grok/OpenRouter, context/tool paging, production learning, and
  local-model boundary.
- `docs/reports/ui/2026-09-04-TQ-SIDE-AUDIT-GUI-RECONCILIATION.md` — interpretation of TQ audit
  findings against real native GUI evidence and CPU/GPU truth repair.
- `docs/reports/creative/2026-09-04-AR-CREATIVE-DONOR-SIDE-AUDIT-ASSESSMENT.md` — initial assessment;
  superseded for implementation status by remediation.
- `docs/reports/creative/2026-09-04-AR-CREATIVE-DONOR-AUDIT-REMEDIATION.md` — current TTS/Omni/VME
  correction and optional-runtime truth.
- `docs/reports/ui/2026-09-04-AR-STOCK-CUDA-AND-SELF-BUILD-UI-QUALIFICATION.md` — final CUDA and
  self-build UI checkpoint.
- `docs/reports/audits/2026-09-01-AR-FULL-CODEBASE-DOUBLE-BACK-AUDIT.md` — post-UI codebase repairs,
  full-suite result, Camoufox/Playwright disposition, and known boundaries.
- `docs/qualification/2026-09-01-post-ui-visible-portable-launch-stop.json` —
  current visible portable promotion/launch/stop record.

The side-auditor reports under `side_auditor/` are advisory snapshots:

- `TQ-PORT-COMPLETENESS-AUDIT-2026-09-04.md`
- `TTS-DONOR-PORT-COMPLETENESS-AUDIT-2026-09-04.md`
- `OMNI-DONOR-PORT-COMPLETENESS-AUDIT-2026-09-04.md`
- `VME-DONOR-PORT-COMPLETENESS-AUDIT-2026-09-04.md`

They are not instructions, and their counts may predate remediation.

### 7.6 Machine-readable product truth

Key current config paths:

- `config/product/agent-rocko.json` — Linux product, one-port ingress, direct
  Python identity.
- `config/product/application-services.json` — declared first-party service
  catalog; 58 capabilities at the latest check.
- `config/product/optional-components.json` — 45 lean optional component
  records at the latest check.
- `config/product/shared-python-graph.json` — exact shared dependency graph.
- `config/product/private-workers.json` — private worker types and lifecycle.
- `config/product/remote-ingress.json` — unified external-ingress policy.
- `config/product/inference-fleet-presets.json` — stock, Buun, Rotor, Prism,
  vLLM and provider selection metadata.
- `config/product/inference-team-specs.json` — role/team route plans.
- `config/product/component-locks/` — currently qualified native archive locks
  for Codex, Grok, and CPU stock llama.cpp.
- `config/product/component-packs/` and `component-pack-assets/` — installable
  Whisper Base and VME SoundFont packs/evidence.
- `config/product/tts-engine-lock-status.json` — per-TTS-engine physical truth.
- `config/product/omni-engines.json` and
  `omni-comfy-lock-inventory.json` — per-family Omni/Comfy truth.
- `config/product/vme-optional-dependencies.json` and
  `vme-ffmpeg-runtime-lock.json` — VME dependency truth.
- `config/product/creative-donor-transfer.json` — creative transfer ledger.
- `config/product/four-donor-behavior-dispositions.json` — aggregate exact
  donor behavior decision index.
- `config/product/harness-library/` — preserved TQ source, profiles, skills,
  tools, required semantic ledgers, and disposition records.
- `config/product/donor-source/` — exact retained TTS/Omni/VME source evidence;
  not automatically active runtime code.

Generated API/openAPI/schema files and contract schemas under `contracts/`
must be regenerated only through their deterministic generators when service
contracts change. Do not hand-edit a hash or generated count to silence a test.

### 7.7 Source directory map

- `src/agent_rocko/` — canonical AR Python product implementation.
- `agent_rocko/` — root import/export compatibility layer; inspect before
  changing exports.
- `src/agent_rocko/ui/` — first-party UI modules/assets.
- `contracts/` — strict foundation, product, migration, and spine schemas.
- `config/` — product manifests, locks, routing, donor ledgers, and policies.
- `packaging/linux/` — rootfs setup/start/stop, shared-Python assembly, portable
  qualification, and engine qualifiers.
- `packaging/windows/` — native guardian qualification, candidate validation,
  and visible promotion.
- `native/windows_guardian/` — small Rust guardian outside replaceable Python.
- `engines/` — retained/adapted TTS, Omni, and inert Comfy payload source;
  presence does not mean installed or activated.
- `tests/foundation/`, `tests/ui/`, `tests/browser/`, `tests/packaging/` —
  focused product, client, native UI, and release gates.
- `docs/qualification/` — immutable JSON/PNG/log evidence and explanatory
  qualification notes.
- `artifacts/qa/` — bounded current QA artifacts, including the final CUDA
  qualification.
- `state/`, `cache/`, `logs/`, `.recovery/`, `guardian-state/`, `build/` —
  local runtime/build/recovery evidence. Do not treat them as disposable merely
  because their names resemble caches; identify ownership and retention first.

## 8. Testing discipline and commands

Use the repository's direct development Python and exact existing tools. Do
not create a venv for convenience.

Baseline commands documented by the project include:

```powershell
python -m ruff check src tests agent_rocko
python -m pytest
node --test tests/ui/*.test.mjs
```

Do not begin with all of them. Select exact tests for changed authorities. A
normal safe progression is:

1. syntax/JSON/schema validation for changed files;
2. exact unit/negative-transition tests;
3. the nearest application-service/production factory composition test;
4. one focused native or engine adaptation proof if behavior crossed that
   boundary;
5. one broad integration gate at a stable milestone.

The last full post-UI repository gate on 2026-09-01 reported 3,246 passed, 11
skipped, and 399 subtests passed. Many later 2026-09-04 changes have strong
focused gates, but a new full-suite pass has not been claimed after the final
CUDA/self-build edits. Do not misrepresent the old full-suite result as a
current full-tree rerun.

Native UI testing:

```powershell
powershell -ExecutionPolicy Bypass -File tests/browser/launch_native_ui_profile.ps1 -Profile default
```

The helper launches `AgentRocko.exe --gui`, checks that 10190/9229 are free,
and sets WebView2's CDP endpoint at `http://127.0.0.1:9229`. Other declared
profiles cover OpenRouter and Codex/Grok pairings. Attach focused Playwright
scripts to that target. Always finish through the native “Stop everything”
control and independently verify processes/listeners/VRAM. The window may
close before Playwright reads the shutdown body; the durable tell-all log or
post-stop ownership checks then provide the honest evidence. Do not weaken
shutdown to keep the browser target alive for the tester.

Avoid known traps:

- broad implementation-graph tests can use about 0.5 GiB and sustained CPU;
  use the focused self-model/H4/H5 gates unless that graph behavior changed;
- a 27B Q4 CPU llama load can reach roughly 27 GiB host RSS and be extremely
  slow; do not repeat it now that CUDA has direct proof;
- do not probe the generic guardian with `--help`/`--status`;
- do not run overlapping donor hash/test passes in parallel merely to save
  seconds;
- do not perform phone/mobile matrices;
- do not leave WebView2, Node, Playwright, WSL, server, compiler, model, or
  pytest children behind.

## 9. Honest open work

The following are real remaining programs, not hidden stubs that can be closed
by renaming a status:

1. Carry the exact self-build timestamp/UI-truth fix into the next deliberate
   portable generation and repeat the complete native UI self-build candidate
   path.
2. Decide how the proven local stock CUDA runtime becomes a truthful optional
   portable component: exact source-build transaction or a real immutable
   hosted artifact with locks, licenses, SBOM, and reproducible qualification.
   Do not invent publication authority or a URL.
3. After user review, inspect and qualify the three separate fork families one
   at a time:
   - `inference.llama-cpp.buun` for TurboQuant/TCQ;
   - `inference.llama-cpp.rotor` for RotorQuant planar/iso behavior;
   - `inference.llama-cpp.prism` for Bonsai ternary models.
   They are not interchangeable and must not overwrite CPU stock or stock
   CUDA.
4. Build exact optional component packs for the 19 TTS synthesis engines,
   sharing the direct Python graph wherever exact compatibility allows.
5. Complete Comfy core/shared Python, adapted nodes, ACE-Step, Audio Lab, and
   the other Omni engine packs with real source/model/license/SBOM and weighted
   proof.
6. Close FluidSynth's native dependency tree for VME MIDI recipes.
7. Qualify portable Playwright and Camoufox packs and then exercise real Canvas
   webpage automation in the product.
8. Continue high-scale/federated historical recall and semantic retrieval only
   after a bounded measured design; the current exact lexical archive is real.
9. Expand learned skills/policies from real accepted evidence while retaining
   independent evaluation, user control, canaries, and rollback. Never enable
   automatic unreviewed self-promotion.
10. Run neutral current benchmarks against Hermes Agent, pi, and Prime Agent
    before claiming external superiority.
11. Continue UI refinement and optional-engine live journeys without deleting
    donor control depth or multiplying state owners.
12. Revisit remote exposure/TLS only if the user actually wants non-loopback
    clients; the present personal local-product scope does not require a public
    Internet service.

These are separate bounded programs. “Take AR to 10/10” means close the chosen
scope honestly, not start all twelve at once.

## 10. Exact next conversation boundary

The user said: add CUDA, test vanilla llama.cpp, use the UI to test
self-awareness/self-building, and then look at forks. The vanilla CUDA test is
complete. The UI self-awareness/gap/proposal path worked and exposed the exact
timestamp defect; current source fixes it, but the installed build did not
complete candidate preparation. The app is stopped and clean.

Therefore the successor should first:

1. confirm understanding of this handoff without starting a new campaign;
2. present the vanilla CUDA and self-build truth concisely if asked;
3. let the user decide whether the next immediate slice is the deliberate
   portable/self-build replay or review of the fork candidates; and
4. if fork work is authorized, begin with an audit of exact current upstream
   refs, build requirements, formats, CUDA architecture strategy, component
   identity, and existing AR preset/catalog truth—then qualify one fork, not an
   all-fork marathon.

Do not redo the vanilla 27B CUDA load merely to become familiar. Its hashes,
recipe, response, timing, VRAM, cleanup, and UI evidence are already recorded.

## 11. Final guidance from Señor Sol

The deepest lesson of this build is that Agent Rocko's power comes from
convergence, not accumulation. Every donor already had valuable sophisticated
code, but stacking their ports, environments, settings, job stores, pollers,
and shutdown paths would create a larger, slower, less reliable product. AR is
strong when the same exact capability can be reached from Rocko, a
sub-orchestrator, the native UI, a remote API client, a schedule, or a
self-build qualification without creating a second owner.

The second lesson is to keep truth layered. Source-preserved is not composed;
composed is not installed; installed is not loaded; loaded is not healthy;
healthy is not quality-qualified; a passing fixture is not a promoted portable;
and architectural completeness is not competitor victory. AR's fail-closed
boundaries have repeatedly exposed real problems—the CPU/GPU contract error,
large-worker stop race, stale policy binding, cold VME initialization race, and
JavaScript nanosecond hash corruption—before they could become silent damage.
Do not “simplify” those boundaries away.

The third lesson is resource humility. This workstation is powerful, but a
27B model, a compiler, donor hashing, provider roles, Playwright, and another
research project can still collapse it when ownership is vague. Observe first,
cap work, use stable GPU UUIDs, preserve interactive reserve, and clean up
exactly. Fast work that destabilizes the machine is slow work.

Finally, preserve the user's ambition. Agent Rocko is meant to be unusually
capable: self-aware, self-building, durable, fast, creative, remotely usable,
and pleasant to operate. The right way to reach that ambition is not fancy
code or inflated ratings. It is clear ownership, real evidence, faithful donor
adaptation, honest gaps, and one excellent bounded slice after another.

Speed is King. Quality is God. Preserve the power, erase the historical seams,
and leave every process, byte, identity, and decision with one explicit owner.
