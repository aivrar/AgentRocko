# Agent Rocko Design Concepts

Status: Living product and architecture journal  
Started: 2026-08-14

Current authority note (2026-08-27): sections 3, 9, and 10 retain historical
alternatives from earlier discussion. Section 11, `CURRENT-USER-DIRECTIVES.md`,
and ADR 0010 supersede them where they conflict. The endpoint is one Agent
Rocko Linux distro, one directly installed AR-owned Python by default, the VME
distro rather than the separate VME Windows build, and one public ingress at
`127.0.0.1:10190`.

This file records major Agent Rocko product concepts discussed with the user. Each concept distinguishes the user's intended outcome from engineering implications and open decisions. Future concepts should be appended rather than silently replacing earlier intent.

## Exact-instance TTS artifact metadata boundary

When Rocko needs to inspect a TTS result, it resolves the requested build,
instance, and capability through shared ingress before reading the artifact's
metadata. The resulting artifact reference and immutable metadata describe one
exact output; this read contract does not return audio bytes, transfer an
artifact, synthesize speech, or mutate TTS state. A missing, ambiguous,
expired, or invalid exact route must make no backend read, and adapter-level
transport or response failures remain distinguishable from routing outcomes.

## 1. Product ambition

### User intent

Agent Rocko is intended to surpass the popular agent harnesses rather than merely reproduce them. It should combine strong model access, durable orchestration, self-knowledge, self-development, recovery, media creation, and local hardware utilization into one coherent product.

Agent Rocko should take full advantage of supported SDK and authenticated-user execution paths, including Codex and Grok-style logged-in usage where permitted and technically available. Subscription-backed execution should remain distinct from separately billed API operations so the user understands which authority and billing path is being used.

### Engineering implications

- Treat provider SDKs, native authenticated CLIs, local models, and paid APIs as separate provider classes.
- Record provider identity, authority, billing mode, capabilities, and restrictions in routing decisions.
- Preserve explicit confirmation gates for separately billed operations.
- Qualify models and providers by observed performance in specific roles rather than reputation alone.

## 2. Self-aware codebase

### User intent

Agent Rocko should understand its own implementation well enough to explain, debug, repair, extend, and rebuild itself. When the user discovers a useful capability in another harness that Rocko lacks, the user should be able to ask Rocko to build that capability into itself.

This is operational self-knowledge, not an abstract claim of consciousness. Rocko should maintain an accurate working model of its source, runtime, configuration, tests, dependencies, capabilities, and current deployed version.

The competitive watchlist in Section 25 is a maintained source of possible improvements for this loop. The watchlist, self-aware codebase, evaluation laboratory, candidate-build system, transactional updater, and recovery executable are parts of one connected competitive-evolution capability rather than unrelated product features.

### Desired capability loop

```text
User identifies a missing capability
        ↓
Rocko maps the relevant parts of its own implementation
        ↓
Rocko designs a bounded integration
        ↓
Rocko implements it in a candidate version
        ↓
Rocko tests and independently reviews the change
        ↓
Rocko stages and promotes the candidate
        ↓
Rocko restarts safely
        ↓
Rocko verifies the capability after restart
        ↓
Rocko resumes the original user objective
```

### Engineering implications

- Maintain a current source and capability index.
- Connect source files, APIs, tests, skills, configuration, runtime processes, and deployed artifacts through a queryable workspace graph.
- Keep durable managed-operation state independent of any one model turn.
- Require explicit user authority for self-modification and deployment.
- Build immutable candidate versions rather than rewriting the running version in place.
- Use independent verification and review before promotion.
- Retain the last healthy version until post-restart verification succeeds.

## 3. One combined portable distribution

### User intent

TQ Server, Omni Studio, TTS Server, and Video Maker Editor should be delivered as one portable Agent Rocko distribution. The user should be able to move and run the complete system as one product rather than manually assembling four unrelated applications.

### Runtime principle

The distribution owns one canonical Python installed into directly. Compatible
dependencies are shared by default. Separate processes remain valid ownership
or reliability boundaries, but a separate venv/runtime is an exception that
requires a proven incompatibility rather than an inherited donor layout.

### Proposed structure

The Windows-root tree below is retained as an earlier alternative, not the
current target. The current target is an Agent Rocko Linux distro containing
the AR-owned Python, migrated capability providers, shared storage and resource
authority, private compatibility runtimes only when proven necessary, and one
public Agent Rocko ingress.

```text
Portable Windows root
├── AgentRocko.exe
├── AgentRockoRecovery.exe
├── versions/
├── state/
│   ├── recovery/
│   ├── logs/
│   └── discovery/
└── wsl/
    └── AgentRocko.vhdx
        ├── TQ environment and control plane
        ├── Omni environment and workers
        ├── TTS environment and workers
        ├── VME support services
        ├── shared model and download storage
        ├── shared capability discovery
        └── shared GPU broker
```

### Engineering implications

- Port compatible Python, Torch, Transformers, and vLLM stacks to the canonical
  distro Python; preserve only proven incompatibilities as narrow exceptions.
- Share model weights and safe caches where formats and ownership rules permit.
- Standardize service discovery, authentication, lifecycle, logs, and version reporting.
- Resolve the current TTS fixed-path assumptions for the final portable layout.
- Resolve TTS worker port 8200 colliding with Omni's gateway when both occupy one network namespace.
- Give every service a stable application identity and per-instance runtime identity.

## 4. Native Agent Rocko recovery executable

### User intent

A small compiled Windows recovery executable must run independently of Agent Rocko. It continuously polls Rocko and restarts it whenever necessary.

Before a planned self-restart, Rocko can send the recovery executable a message. Rocko then shuts itself down. When the recovery executable detects that Rocko is down, it starts Rocko and sends the saved message back so Rocko can continue the same work.

If Rocko exits unexpectedly without sending a message, the recovery executable restarts it with a generic recovery message containing enough information to diagnose the interruption and resume recoverable work.

The essential principle is:

> Rocko must not depend on Rocko to recover Rocko.

### Planned restart sequence

```text
Rocko is running
        ↓
Recovery executable polls Rocko health
        ↓
Rocko stages and verifies a candidate version
        ↓
Rocko sends a durable restart handoff to the recovery executable
        ↓
Recovery executable atomically stores the handoff outside WSL
        ↓
Rocko shuts itself down
        ↓
Recovery executable detects the stopped process
        ↓
Recovery executable starts the exact requested version
        ↓
It verifies health, readiness, build identity, and instance identity
        ↓
It delivers the stored handoff to Rocko's recovery inbox
        ↓
Rocko acknowledges delivery and reloads the durable operation
        ↓
Rocko verifies the new capability and resumes the original objective
```

### Unexpected exit sequence

If no planned handoff exists, the helper creates a generic event similar to:

> Agent Rocko exited unexpectedly and was restarted by the recovery service. Inspect the preserved exit status and logs, diagnose the failure, reconcile durable operations, and resume only work that remains safe and authorized.

The generic event should include:

- Exit code or termination classification.
- Previous process and instance identity.
- Last known build/version.
- Restart attempt number.
- Relevant log locations.
- Last successful health timestamp.
- Whether the entire distro or only the Rocko process was restarted.
- Whether safe mode or rollback was activated.

### Planned handoff envelope

A planned restart message should be structured data rather than only free-form prose. Example:

```json
{
  "schema": "agent-rocko.recovery-handoff",
  "schema_version": 1,
  "type": "planned_self_restart",
  "operation_id": "op-123",
  "reason": "Installed a new harness capability",
  "expected_build": "sha256:...",
  "resume_instruction": "Verify the new capability and continue the original request.",
  "rollback_build": "sha256:...",
  "created_at": "2026-08-14T00:00:00Z",
  "nonce": "one-time-value"
}
```

The envelope wakes the new Rocko instance, but it does not replace durable operation state. Rocko reloads the authoritative operation, receipts, permissions, and checkpoints from durable storage.

### Recovery executable responsibilities

The recovery executable should remain intentionally small. It should:

- Monitor exact Rocko process and instance identity.
- Distinguish a planned restart from a crash.
- Atomically store recovery handoffs outside the WSL distro.
- Start an exact immutable Rocko build.
- Start or recover the portable WSL distro when necessary.
- Poll separate liveness and readiness endpoints.
- Verify expected build and instance identity.
- Deliver each handoff once and require acknowledgment.
- Preserve crash and restart logs.
- Enforce retry limits and exponential backoff.
- Roll back to the last healthy version after candidate failure.
- Enter a minimal recovery/safe mode after repeated failures.

It should not contain agent reasoning, model routing, application-specific orchestration, or a second copy of Rocko's control plane.

### Two-tier recovery and capsule supervision

Process-separated orchestrators allow recovery to operate at the smallest correct scope. The architecture should have two deterministic supervision tiers:

```text
Native Windows Recovery Guardian
    survives Rocko and the portable WSL distro
                    |
                    v
Portable-distro Orchestrator Fabric
    registry + durable event/state access + capsule supervisor
    resource/lease reconciliation + recovery inbox delivery
                    |
          +---------+---------+
          |         |         |
      AR master   Sub-A     Sub-B ...
       capsule    capsule    capsule
```

The Windows guardian remains the external survival root. It starts or repairs the distro and exact fabric build, retains out-of-distro handoffs, enforces retry/rollback, and can perform full-suite recovery. The in-distro capsule supervisor performs ordinary exact-process start, stop, drain, restart, health, readiness, and handoff delivery for AR and individual sub-orchestrators.

The capsule supervisor is deterministic infrastructure, not an agent. It does not decide objectives, read private content unnecessarily, invent work, or compete with Rocko. It applies already-authorized lifecycle commands and reports exact results.

### Restart scope matrix

| Change or failure | Normal restart scope |
|---|---|
| One orchestrator's prompt/configuration, private skill, adapter, or capsule-owned code | That capsule only |
| One capsule's corrupted state, crash, leak, or wedged tools | Quarantine/restart that capsule only |
| One optional engine or capability pack | Drain and restart the exact service and dependent jobs/capsules only |
| Shared Rocko core with backward-compatible capsule protocol | Rolling capsule update, normally canary first |
| Gateway, registry, broker, supervisor, incompatible protocol, or durable-schema change | Coordinated fabric/control-plane maintenance |
| Portable distro, kernel/WSL integration, foundational runtime, or uncertain global corruption | Full guardian-managed maintenance restart |

The self-builder must declare the affected components and calculated restart scope in its proposal. Rocko should choose the narrowest scope supported by dependency evidence, but must not understate a shared-library, protocol, storage-schema, or security-boundary change as capsule-local.

### Scoped capsule self-update and restart

An individual orchestrator can update and restart without pausing AR or unrelated orchestrators when its candidate is isolated and compatible with the running fabric:

1. Build the candidate beside the active immutable capsule build.
2. Run preflight, contract, regression, security, and recovery tests without modifying the active capsule.
3. Confirm compatibility with the current fabric protocol, shared schemas, project contracts, and endpoint lease model.
4. Stop admission of new work to that capsule while all others continue normally.
5. Reach a declared safe point: complete, cancel, checkpoint, or explicitly mark the exact active operation non-resumable.
6. Persist context watermarks, inbox/outbox positions, operation state, owned workers, leases, project transactions, and recovery instructions.
7. Send a capsule-addressed, authenticated restart handoff to the capsule supervisor.
8. Stop only the exact capsule process tree and release or preserve its exact resources according to the handoff.
9. Start the requested candidate by immutable build identity.
10. Verify process identity, build, liveness, readiness, permissions, project mounts, and resource ownership.
11. Deliver the handoff exactly once to that capsule's recovery inbox and require acknowledgment.
12. Run post-restart capability checks, roll back on failure, and resume the original operation from its durable safe point.

AR can observe this lifecycle if permitted, but AR does not have to restart. Sibling capsules continue using their own processes and leases. The shared scheduler must temporarily exclude the restarting capsule without treating its absence as global failure.

### Capsule recovery handoff

The existing recovery envelope should gain exact recipient and scope fields, conceptually including:

- `recipient_capsule_id` and previous instance identity.
- `restart_scope` such as capsule, service, fabric, or full suite.
- Candidate and rollback build identities.
- Durable operation and checkpoint identities.
- Inbox/outbox/event watermarks.
- Owned child processes, workers, jobs, and resource leases with drain/reconcile policy.
- Required post-start checks and success deadline.
- Visibility classification so a helper or master cannot read private prose it does not need.

The free-form "message to self" remains useful as a user-readable continuation note, but authoritative state stays in durable typed records. Sensitive capsule content remains encrypted or stored inside its authorized state domain; the supervisor can route an opaque handoff without understanding it.

### Master Rocko restart while sub-orchestrators continue

AR's master intelligence must be a capsule above the deterministic fabric rather than the sole owner of the registry, scheduler, event history, or sub-orchestrator processes. During a scoped AR restart:

- The fabric continues supervising sub-orchestrators, shared endpoints, leases, and durable messages.
- Sub-orchestrators continue within their existing objectives and authority, but cannot obtain new AR-only decisions or expanded authority while AR is unavailable.
- Messages for AR accumulate durably with sequence/watermark identities.
- The UI reports that the master is restarting while showing independently available orchestrators according to user permissions.
- Interactive resource reserves prevent background capsules from consuming all capacity before AR returns.

After the guardian or capsule supervisor starts AR, AR receives its planned or generic recovery message and performs a bounded reconciliation:

1. Verify its own build, authority, self-knowledge index, and recovery envelope.
2. Load the durable orchestrator registry and visibility grants.
3. Reconcile messages and events since its last acknowledged watermark.
4. Ask visible capsules for status packets in parallel: identity, build, objective status, operation/checkpoint, workers, leases, blockers, recent outputs, and attention needed.
5. Ask the fabric—not private content—for liveness/resource reconciliation of capsules outside AR's content visibility.
6. Compare durable lease records with actual processes/endpoints and repair stale ownership without duplicating active work.
7. Reconcile shared-project revisions and incomplete cross-capsule transactions.
8. Report material changes or recovery concerns to the user.
9. Resume AR's own objective and coordination duties.

This is reconstruction from durable identities and watermarks, not replaying every chat into AR's context. AR checks all capsules it is allowed to know about at the detail level the user granted.

### Full guardian-managed maintenance

Some maintenance legitimately requires the entire suite or distro to pause. The Windows guardian then coordinates a global checkpoint barrier:

1. Announce maintenance and stop new admissions.
2. Let each capsule and service report complete, checkpointed, canceled, draining, or non-resumable status by a deadline.
3. Persist exact process, job, lease, project, event-watermark, and build manifests.
4. Store an authenticated full-maintenance handoff outside the distro.
5. Stop services in dependency-aware order and verify termination without broad process killing.
6. Apply or select the exact immutable candidate; keep the last healthy suite manifest.
7. Restart the distro and foundational fabric first.
8. Restore the registry, gateway, resource broker, event access, and capsule supervisor.
9. Start AR and previously active capsules according to policy and available resources, without duplicating jobs still owned by adopted services.
10. Deliver each capsule's private handoff to its own inbox and the master maintenance message to AR.
11. Reconcile in parallel, run staged health/capability checks, and roll back coherently if foundational qualification fails.
12. Resume admissions and show the user exactly what resumed, restarted, rolled back, failed, or needs attention.

An engine job can resume only when that engine provides a qualified checkpoint/adoption mechanism. Otherwise Rocko reports an interrupted recoverable, retryable, or failed operation honestly and does not claim seamless continuation.

### Mixed-version and rolling-update requirements

Independent restarts require bounded mixed-version operation:

- Every fabric, capsule, message, event, lease, job, and artifact contract is versioned.
- Each capsule is pinned to an immutable build and declares supported protocol ranges.
- New readers tolerate older supported records; new writers avoid fields older active consumers cannot safely interpret.
- Durable-schema changes use expand/migrate/contract phases rather than destructive one-step replacement.
- Shared-core updates can restart a canary capsule first, then roll through selected capsules while the rest continue on the previous healthy build.
- An incompatible capsule remains stopped or on its previous build rather than forcing an unplanned global restart.
- Security fixes may require an enforced coordinated boundary, but the reason and affected scope remain explicit.

### Scoped-recovery principle

> Restart the smallest proven ownership boundary. A sub-orchestrator can rebuild and recover alone; AR can restart while the company keeps working; and the native guardian remains available when the fabric or entire portable distro truly needs a clean recovery.

## 5. Recovery ownership within the combined distribution

### Initial direction

The native recovery executable should own the survival boundary for:

1. The portable WSL distro.
2. The small deterministic orchestrator fabric and capsule supervisor.
3. Selection, startup, health qualification, and rollback of the master Rocko capsule.

The fabric supervises exact master/sub-orchestrator capsule processes but does not reason about their work. After master Rocko becomes healthy, Rocko reconciles the capsules it is authorized to see and coordinates Omni, TTS, VME, and other capability services. This keeps the trusted recovery root small while allowing scoped capsule restarts and preserving one clear intelligent suite authority.

The helper may eventually expose basic service-level recovery primitives, but it should not evolve into a competing orchestrator.

## 6. Self-update and rollback model

### Required properties

- Running versions are immutable.
- Builds are content-addressed or identified by a cryptographic manifest.
- A candidate is staged beside the current healthy version.
- Pre-restart tests and integrity checks must pass before promotion.
- The recovery executable launches the candidate by exact identity.
- Post-restart health and capability checks determine success.
- Failed candidates cannot overwrite or destroy the previous healthy version.
- Repeated failures trigger rollback and safe mode rather than an infinite restart loop.
- Promotion, rollback, and recovery produce durable receipts visible to Rocko and the user.

## 7. Open design decisions

These items remain to be worked through:

1. The exact Windows-to-Rocko control channel: named pipe, authenticated loopback HTTP, or both.
2. The liveness, readiness, version, and recovery-inbox API contracts.
3. How recovery envelopes are authenticated, encrypted if necessary, acknowledged, archived, and garbage-collected.
4. The exact dependency classifier and compatibility rules that decide when a proposed change exceeds capsule-local restart scope and requires selected-service, fabric, or full-distro maintenance.
5. Safe-mode capabilities and user interface.
6. Candidate promotion and rollback directory layout.
7. How active GPU/model jobs are drained, canceled, or recovered before a planned restart.
8. How VME project operations and media jobs participate in suite-wide restart checkpoints.
9. How the shared GPU broker reconstructs leases after a process or distro restart.
10. Whether multi-node recovery eventually uses one elected recovery authority or one helper per host.

## 8. Working documentation rule

Major product ideas, architecture decisions, and unresolved concerns discussed with the user should be recorded in this file or a linked focused design document. Entries should retain:

- The user's intended outcome.
- The proposed engineering interpretation.
- Safety and recovery boundaries.
- Open decisions and alternatives.
- The date or revision context when material.

Discussion should not be treated as final approval to implement a concept. Implementation begins only when the user explicitly requests it or approves a concrete build plan.

## 9. Shared dependency environments in the combined distro

### User concern

Omni Studio and TTS Server contain many large dependencies and specialized environments, including multiple Torch, Transformers, CUDA-extension, and vLLM combinations. In one combined portable distro, unnecessary duplication should be reduced and compatible environments should be shared where practical.

### Architecture decision

The combined distro should share **compatible runtime environments**, but Omni and TTS should not be forced into one universal mutable Python environment.

Environment ownership should be based on an exact compatibility contract rather than application name. If two workers require the same Python ABI, Torch build, CUDA runtime expectations, Transformers version, native extensions, patches, and package lock, they may use the same immutable environment. If any material requirement differs, they must use separate environments.

### Proposed environment pool

```text
/opt/agent-rocko/
├── envs/
│   ├── <environment-contract-hash>/
│   ├── <environment-contract-hash>/
│   └── ...
├── app-bindings/
│   ├── tq/<role> -> ../../envs/<hash>
│   ├── omni/<engine> -> ../../envs/<hash>
│   └── tts/<engine> -> ../../envs/<hash>
├── package-cache/
├── model-store/
└── runtime-manifests/
```

Each environment contract should include at least:

- Python implementation and exact ABI version.
- Torch version and CUDA build.
- Transformers, Accelerate, tokenizers, and Hugging Face Hub versions.
- vLLM or vLLM-Omni version where applicable.
- Native extension and compiler/runtime requirements.
- Engine-specific source revisions and local patches.
- Platform and GPU architecture constraints.
- Complete lockfile or canonical package manifest hash.

### What should be shared

- The host NVIDIA driver and WSL CUDA bridge.
- Downloaded wheels, source archives, and build caches.
- Hugging Face and other model blobs where cache ownership is safe.
- Model weights through a canonical shared model store.
- Exact immutable environments when their full contracts match.
- Common non-Python tools when exact versions are compatible.
- Environment creation, integrity checking, garbage collection, and repair logic.

### What should remain isolated

- Writable `site-packages` state.
- Environments with different Torch or CUDA-extension ABIs.
- Different vLLM generations or locally patched engine builds.
- Engines requiring incompatible Transformers or NumPy versions.
- Experimental or unqualified dependency upgrades.
- Per-worker temporary files, compiled runtime state, and process-local CUDA state.

### Storage-efficiency strategy

Separate logical environments do not need to duplicate every byte. Because they live on the same distro filesystem, the environment manager can reuse a central package cache and use hardlinks, reflinks, or another verified content-addressed mechanism for identical files. This preserves dependency isolation while obtaining much of the disk-space benefit of a shared environment.

Environment directories should be immutable after qualification. Updating an engine creates a new environment hash, runs qualification, changes the application binding after approval, and preserves the previous environment for rollback.

### Current compatibility warning

The present Omni and TTS stacks include materially incompatible dependency islands. Examples include separate MOSS environments, TTS engine overrides, differing Torch versions, a Voxtral vLLM-Omni stack, and differing Transformers and NumPy requirements. Combining these into one environment would make upgrades and debugging fragile.

The goal is therefore:

> Share identical environments by verified contract, share identical files by content, and isolate everything with an ABI or behavioral difference.

This environment pool is separate from GPU coordination. Processes may share physical GPUs through the suite GPU broker while continuing to run from different dependency environments.

## 10. Python version policy

### User question

Can the combined Agent Rocko distribution use one latest stable Python version for the entire suite?

### Decision

Agent Rocko may have one **preferred/default Python series**, but it should not require every AI engine to use that Python ABI.

As of 2026-08-14, Python 3.14 is the latest stable feature series and Python 3.14.6 is the current maintenance release. Current suite source does not uniformly target it:

- TQ declares `requires-python = "==3.13.*"` in both `pyproject.toml` and `uv.lock`.
- Omni's MOSS-SoundEffect installer explicitly creates a Python 3.12 environment when available and requires at least Python 3.12.
- Omni and TTS depend on numerous binary and CUDA packages whose Python-wheel and ABI support can lag a new Python feature release.
- Model-specific source trees and locally patched runtimes may encode narrower Python assumptions than their top-level application.

Moving all engines to the newest Python would therefore be a coordinated compatibility and qualification project. It could require source builds, patching upstream packages, rebuilding native extensions, and requalifying every engine. It should not be imposed merely to make the package layout appear simpler.

### Proposed policy

1. Install one preferred Python for Agent Rocko's control-plane utilities and new pure-Python code.
2. Keep a small approved set of Python runtimes in the environment pool for engine compatibility.
3. Key every immutable environment by its exact Python ABI and dependency contract.
4. Prefer the current baseline for new engines when their complete dependency graph supports it.
5. Retain an older Python only while at least one supported engine requires it.
6. Periodically run a migration matrix against the next preferred Python and remove older runtimes only after all bound engines pass qualification.
7. Do not compile large AI stacks from source on an end user's machine merely to force support for the newest Python.

### Product behavior

The user should experience one Agent Rocko product and should not have to manage Python versions manually. The environment manager selects the correct immutable runtime capsule for each service or model worker.

The concise rule is:

> One preferred Python for the product, multiple Python ABIs only where engine compatibility requires them.

## 11. Ground-up consolidation and canonical Python baseline

### User clarification

The four existing applications are working source products and provide proven behavior, integrations, tests, and engine recipes. They are not immutable packaging constraints for the new combined Agent Rocko distribution.

Agent Rocko is being built as a fresh unified product. Because the combined distro starts from a controlled foundation, all first-party code and every dependency that can reasonably be rebuilt should begin on the same canonical Python version. Smaller alternate Python runtimes are acceptable for upstream libraries that truly cannot yet run on that baseline, but exceptions should be intentional and limited rather than inherited automatically from the four historical distros.

### Revised foundation

The default architecture is:

1. Select one exact canonical Python release for the Agent Rocko distro.
2. Port TQ, Omni, TTS, and VME support services to that baseline while preserving their proven behavior.
3. Rebuild native libraries and extensions inside the Linux application environment as required.
4. Patch or adapt upstream repositories when a bounded compatibility repair is maintainable.
5. Create a smaller exception runtime only when an engine cannot safely or reasonably be brought onto the canonical baseline.
6. Record every exception with its reason, owner, qualification evidence, and removal conditions.

This makes one Python version the rule and compatibility runtimes the exception.

### Relationship to the existing applications

The existing four applications should be treated as:

- Authoritative references for current product behavior.
- Sources of working implementations, tests, API contracts, models, build recipes, and qualification evidence.
- Migration inputs for the combined distribution.
- Evidence that must be preserved or deliberately superseded during consolidation.

They should not force Agent Rocko to retain duplicated distros, historical paths, old ports, or unnecessary environment boundaries.

### Optional capability packs

The initial Agent Rocko installation should remain useful without downloading every local engine, repository, library, or model. Heavy capabilities should be represented as optional packs, for example:

```text
Agent Rocko core
├── TQ hosted/authenticated providers
├── Local llama.cpp engine pack          (optional)
├── Local vLLM engine pack               (optional)
├── Omni ComfyUI pack                    (optional)
├── Omni audio/model engine packs        (optional by family)
├── TTS engine packs                     (optional by family)
├── Model packs                          (optional and separate from engines)
└── VME production/render capabilities   (core or selectable product pack)
```

An engine pack and its models are separate choices. A user may install an engine without downloading every supported model, use external/provider engines instead of local ones, or omit an entire built-in subsystem.

### Capability-pack contract

Every optional pack should declare:

- Pack identity, version, and update channel.
- Source repository and pinned revision or release.
- Canonical Python compatibility.
- Torch, CUDA, compiler, and native-library requirements.
- Build and rebuild recipe.
- Patch set owned by Agent Rocko.
- Download and installed-size estimates.
- Supported GPUs and execution modes.
- Models offered separately for that engine.
- Health checks and bounded qualification tests.
- Services, routes, tools, and UI capabilities activated by installation.
- Upgrade, rollback, repair, and removal procedures.

### Update behavior

Repositories, libraries, engines, and models should be individually installable, repairable, removable, and updatable without rebuilding the entire portable distribution.

From the user's perspective this is an in-place update. Internally, safety-sensitive updates should be transactional:

```text
resolve update
    ↓
download or fetch source
    ↓
build against canonical Python
    ↓
apply owned compatibility patches
    ↓
run pack qualification
    ↓
stage new pack revision
    ↓
atomically switch the active binding
    ↓
retain prior revision for rollback
```

This provides easy updates without mutating the only working copy or losing rollback. Agent Rocko should be able to perform the fetch, rebuild, qualification, activation, recovery, and later cleanup itself under user authority.

### Python migration policy

The canonical Python version is exact and release-pinned for a given Agent Rocko platform revision. Moving to a newer Python is a coordinated platform migration:

1. Build the new Python runtime beside the current one.
2. Rebuild all installed first-party and optional packs against it.
3. Run their declared qualification suites.
4. Identify unavoidable exception runtimes.
5. Promote the new platform atomically.
6. Preserve the previous platform for rollback until post-upgrade verification passes.

The design objective is not to avoid rebuilding. The objective is to make rebuilding automatic, reproducible, observable, and recoverable.

### Consolidation principle

> Start unified, rebuild what Rocko can control, isolate only unavoidable exceptions, and let users install only the capabilities and models they actually want.

## 12. API-first consolidation

### User observation

The four current applications already expose most of their useful capabilities through APIs. Agent Rocko should take advantage of those working control surfaces rather than unnecessarily rewriting engine internals during consolidation.

### Confirmed direction

The combined product should be API-first internally. TQ, Omni, TTS, and VME capabilities become services behind typed, versioned contracts. Agent Rocko discovers the installed capabilities, calls their APIs, observes their jobs and receipts, and coordinates them through the shared control plane.

The current applications already provide substantial API foundations:

- TQ exposes agent sessions, managed operations, model fleets, providers, tools, connectors, Canvas, artifacts, and creator-suite coordination.
- Omni exposes ComfyUI lifecycle and workflows, model workers, GPU placement analysis, audio engines, jobs, assets, outputs, setup, and maintenance.
- TTS exposes engine lifecycle, model workers, speech generation, transcription, audio editing, jobs, projects, voices, devices, setup, and maintenance.
- VME exposes project, timeline, media, render, storage, AI/provider, companion, and system operations through its generated route contract.

### Consolidation strategy

1. Preserve proven service implementations behind their existing APIs.
2. Generate or maintain exact machine-readable route and capability contracts.
3. Add a shared Agent Rocko capability registry above the app-specific APIs.
4. Give TQ/Rocko typed tools that preserve each underlying contract rather than reducing advanced fields.
5. Standardize authentication, discovery, job status, cancellation, errors, receipts, and version reporting.
6. Migrate endpoints gradually into a common namespace only where doing so provides a real product benefit.

### Unified capability model

Each installed capability pack should publish something conceptually similar to:

```json
{
  "capability_id": "omni.comfy.workflow",
  "pack_id": "omni-comfy",
  "contract_version": 1,
  "installed": true,
  "ready": true,
  "routes": [],
  "models": [],
  "devices": [],
  "operations": {
    "install": true,
    "update": true,
    "repair": true,
    "remove": true,
    "start": true,
    "stop": true
  }
}
```

Rocko can then reason about capability presence without assuming that every optional engine or model is installed.

### Remaining common contracts

Although most application behavior is already callable through APIs, the combined product still needs uniform contracts for:

- Optional pack install, build, update, repair, rollback, and removal.
- Model install, verification, relocation, deduplication, update, and removal.
- Shared GPU planning, reservation, lease renewal, and release.
- Suite-wide service discovery and authentication.
- Health, readiness, exact build identity, and dependency-environment identity.
- Cross-service jobs, cancellation, progress, artifacts, and durable receipts.
- Planned restart, crash recovery, and continuation handoff.
- Transactional platform and canonical-Python migration.

Some bootstrap and recovery actions cannot depend entirely on the application APIs because those APIs may be unavailable during failure. The native recovery executable and minimal distro bootstrap remain the external survival boundary.

### Important integration rule

Existing high-level adapters must not discard capabilities exposed by the underlying API. In particular, Agent Rocko's typed creator tools must carry Omni GPU pools and placement policies end to end instead of collapsing them to one selected device.

### API-first principle

> Keep the proven engines, make every optional capability discoverable and controllable through exact contracts, and let Agent Rocko become the unified intelligence above them.

## 13. Internal calls versus service APIs

### User question

When all four applications live in one combined distro, should Agent Rocko continue using internal APIs for most operations, or should components call each other directly because they are now colocated?

### Decision

Every cross-component operation should retain a typed contract, but not every contract must travel through TCP/HTTP.

The combined distro should use a hybrid execution model:

- Direct function calls inside one process and one dependency boundary.
- Local IPC for calls between separately managed services or runtime environments.
- Shared artifact references for large files rather than copying media through JSON APIs.
- Loopback HTTP/WebSocket for Windows UI, WebView, external tools, and compatibility clients.
- Transport-independent typed contracts so a capability can later move between direct, local-service, or remote-node execution without changing agent semantics.

### Boundary rule

```text
Same process + same runtime contract
    → direct typed function call

Different process, environment, lifecycle, privilege, or failure boundary
    → typed service call over local IPC

Windows UI, external client, or compatibility integration
    → authenticated loopback HTTP/WebSocket

Large models, media, and artifacts
    → shared content-addressed storage reference plus metadata contract
```

### Why service boundaries still matter in one distro

Omni, TTS, rendering, local model fleets, and optional engines should normally remain separate worker or service processes because they have independent:

- Dependency and Python environment requirements.
- GPU residency and cleanup behavior.
- Crash and timeout risk.
- Start, stop, repair, and update lifecycles.
- Optional-installation state.
- Resource and permission boundaries.
- Scaling and future multi-node placement needs.

Importing one application's internal modules directly into another application's process would couple their dependencies and failure modes. It would also make independent updates and capability removal harder.

### Recommended internal transports

The exact transport can be selected per contract:

- Direct Python interfaces for Agent Rocko core modules in the same process.
- Unix domain sockets for low-overhead Linux service calls within the distro.
- Local HTTP or gRPC where existing servers and tooling make it practical.
- A durable job/event channel for long-running asynchronous work.
- Shared content-addressed files for models, audio, video, images, and large artifacts.
- Loopback HTTP/WebSocket at the Windows and WebView boundary.

Unix-domain or direct transports must preserve the same authentication, authorization, validation, receipts, and observability expected from HTTP. Faster transport is not permission to bypass the contract.

### Control and data planes

Agent Rocko should separate small control messages from large data movement:

```text
Control plane
    capability discovery, placement, start/stop, job creation,
    progress, cancellation, receipts, errors, and recovery

Data plane
    content-addressed models, media, project assets, caches,
    checkpoints, generated outputs, and artifact manifests
```

Control-plane calls carry validated metadata and content references. Large data remains in shared storage and is not repeatedly serialized through Rocko.

### Agent-facing consistency

Rocko's tools should not care whether a capability is executed through an in-process adapter, a Unix socket, loopback HTTP, or eventually a remote node. The capability registry resolves the installed provider and transport while preserving one exact typed operation contract.

### Internal communication principle

> Contracts everywhere; direct calls within a trusted process; local service calls across lifecycle or dependency boundaries; shared references for large data.

## 14. Performance doctrine: speed is king, quality is god

### User requirement

Agent Rocko is a large product that must feel crisp, immediate, and lightweight. Speed applies to chat, first-token response, tool execution, agent startup, parallel delegation, model loading, media jobs, UI interactions, installation, updates, and recovery.

Independent work should prefer concurrency over sequential execution. Bottlenecks, resource traps, stale caches, memory leaks, unnecessary CPU pressure, poor chunking, and unbounded background processes must be detected and controlled. GPU detection and intelligent workload spreading are central to this requirement.

Performance must not come from lowering correctness or output quality. The governing phrase is:

> Speed is king; quality is god.

The paired implementation rule is **no fancy precarious voodoo code**. Speed
and capability must not depend on task-string guesses, model-specific patches,
runtime code injection, hidden monkeypatching, reflection-heavy assembly,
shell-string tricks, implicit global state, retry mazes, silent fallback
success, or fragile environment coincidences. Rocko should prefer small
explicit modules, typed bounded contracts, deterministic state machines,
ordinary dependency injection, and failures that remain visible and
recoverable. A sophisticated product is allowed; precarious implementation is
not.

### Core scheduling rule

```text
Independent + resource-safe work
    → execute concurrently

Dependency-ordered work
    → execute as a DAG with each ready frontier parallelized

Resource-conflicting work
    → admit, resize, relocate, or queue according to measured capacity

Quality-critical verification
    → preserve the required evidence and review even when the fast path finishes early
```

Sequential processing should exist because of a real dependency, ordering requirement, or measured resource conflict—not because it was the easiest implementation.

### Latency as a product contract

Every important operation should expose measurable timing stages rather than only total duration:

- Request receipt and queue delay.
- Routing and policy time.
- Context assembly and retrieval time.
- Worker or agent acquisition time.
- Model cold-load or warm-acquire time.
- Time to first token, first progress event, or first preview.
- Tool execution and external-service time.
- Verification and review time.
- Artifact finalization and persistence time.
- Total wall-clock duration.

Rocko should maintain separate cold and warm performance baselines and track percentile targets such as p50, p95, and p99. Regressions should be visible by build, capability pack, model, device plan, and operation type.

### Responsive chat and agents

- Stream responses, tool progress, and partial artifacts as soon as they are trustworthy.
- Keep the interactive critical path free of maintenance and indexing work.
- Parallelize independent retrieval, workspace inspection, provider probes, and context preparation.
- Keep prompts and tool schemas bounded; do not repeatedly send irrelevant capability catalogs.
- Reuse safe warm provider connections and workers.
- Maintain bounded warm agent capacity where measurements justify it.
- Start independent delegated tasks together and schedule them from a dependency graph.
- Detect overlapping write ownership before parallel workers start.
- Allow fast workers to make progress without waiting for unrelated slow workers.
- Preserve durable receipts so concurrency does not make state ambiguous.

### Resource-aware concurrency

Concurrency is admitted through the shared resource broker. It should account for:

- GPU VRAM, compute utilization, architecture, and interconnect.
- Model weights, KV cache, activation peaks, and temporary workspaces.
- CPU cores, process priority, thread pools, and native-library thread counts.
- Host RAM, cgroup limits, memory pressure, and reclaimable cache.
- Disk and network bandwidth.
- Model-loading and compilation pressure.
- Existing foreground and background operations.

The scheduler should increase concurrency while useful throughput rises and reduce or relocate work when contention harms interactive latency or quality. More processes are not automatically more parallelism.

### Workload classes and priority

Rocko should distinguish at least:

1. Interactive foreground work: chat, UI actions, cancellation, steering, and previews.
2. Active user operations: agent tasks, generation, rendering, and verification.
3. Recovery-critical work: health checks, rollback, and state reconciliation.
4. Background work: indexing, downloads, builds, cache maintenance, and optional qualification.

Foreground and recovery-critical work receive protected latency and resource reserves. Background work must yield, pause, reduce concurrency, or move to idle periods when it interferes with active use.

### Chunking policy

Chunking should be adaptive rather than fixed globally. Chunk size should consider:

- Model context and output behavior.
- GPU and host-memory headroom.
- Serialization and scheduling overhead.
- Media duration, codec, and random-access boundaries.
- Whether chunks can execute independently.
- Quality loss at boundaries.
- Retry cost and progress granularity.

Rocko should avoid both oversized chunks that cause long stalls or OOM failures and tiny chunks whose orchestration overhead dominates useful work.

### Cache governance

Caches must have explicit owners, budgets, metrics, eviction policies, and repair behavior. Rocko should distinguish useful warm cache from stale or leaked state.

- Use bounded LRU/TTL or content-addressed policies where appropriate.
- Track last access, size, rebuild cost, active references, and owning pack.
- Protect actively mapped models and in-progress artifacts from eviction.
- Prefer targeted process/model/cache cleanup over machine-wide cache dropping.
- Deduplicate immutable blobs and package artifacts.
- Reclaim abandoned temporary files, incomplete downloads, obsolete builds, and unreferenced models safely.
- Schedule expensive cache verification and compaction outside the interactive critical path.
- Do not blindly clear the Linux page cache; it is often performance-positive and should be managed through pressure and targeted ownership instead.

### Memory and resource leak control

Every long-lived service and worker type should have a resource lifecycle contract:

- Record CPU RAM, VRAM, file descriptors, threads, child processes, sockets, and temporary storage before and after work.
- Confirm that cancellation and failure release the same resources as success.
- Detect monotonic growth across repeated bounded jobs.
- Recycle workers after a configurable job count, age, fragmentation threshold, or leak signal.
- Quarantine a capability revision that repeatedly fails cleanup checks.
- Attribute orphan processes and GPU allocations to the originating operation.
- Preserve diagnostics before forced cleanup.
- Reconcile resource ledgers after Rocko or distro recovery.

### CPU management

- Bound application and per-pack thread pools.
- Control BLAS, Torch, FFmpeg, compiler, and tokenizer thread counts.
- Use cgroups or equivalent budgets for CPU and memory pressure.
- Avoid polling loops with unnecessarily high frequency.
- Coalesce repeated health, discovery, and filesystem scans.
- Keep builds, downloads, indexing, and compression from starving interactive work.
- Measure before assigning permanent CPU affinity or priority policies.

### GPU utilization

The GPU broker should optimize total useful throughput and interactive latency across all detected cards:

- Select single-GPU execution when it is fastest.
- Use uneven layer splitting for heterogeneous cards when supported.
- Use tensor parallelism when model and topology make it beneficial.
- Route independent Comfy components or unload-separated stages across cards.
- Fill idle GPUs with independent workers or jobs.
- Preserve VRAM headroom for activations and interactive work.
- Revalidate reservations immediately before model load.
- Learn from measured load time, first-token latency, throughput, and OOM history for each hardware plan.

### Quality-preserving fast paths

Rocko should obtain speed through planning, caching, concurrency, appropriate model selection, and progressive delivery—not by silently skipping required validation.

- Use the smallest qualified model or worker for a bounded role.
- Run independent implementation and research tasks concurrently.
- Begin deterministic checks as soon as their inputs become available.
- Separate immediate useful results from slower final verification.
- Escalate to stronger models or reviewers when evidence requires it.
- Cache reusable validated results with exact provenance.

### Performance qualification

Capability packs and platform releases should include performance acceptance tests alongside correctness tests. Qualification should detect:

- Startup and cold-load regressions.
- First-token and first-progress regressions.
- Reduced throughput under safe concurrency.
- Excessive CPU, RAM, VRAM, descriptor, or process growth.
- Cleanup failures after success, error, timeout, and cancellation.
- Interactive latency degradation during background workloads.
- Scheduler decisions that leave usable GPUs idle without a documented reason.

Performance failures should produce evidence and actionable attribution rather than a generic statement that the application is slow.

### Lightweight-product principle

> Load only what the user needs, parallelize every safe frontier, protect the interactive path, account for every resource, and continuously prove that the large system still behaves like a small one.

## 15. Existing TQ chat, worker, verifier, and reviewer orchestration

### User observation

Current TQ Server already contains the core orchestration shape Agent Rocko needs: interactive chat, delegated workers, verification workers, independent reviewers, and an owning orchestrator/conductor.

### Confirmed current structure

TQ has two connected execution modes.

#### Interactive chat orchestration

An ordinary chat agent can answer directly, use tools, delegate one bounded helper, or select a larger orchestration shape when the task genuinely benefits from specialization, independence, or parallel ownership.

The orchestrator profile currently directs TQ to:

- Inspect one shared workspace view rather than making every helper rediscover the repository.
- Choose an explicit coordination shape.
- Parallelize independent tasks only when multiple ready execution slots exist.
- Dispatch workers with bounded assignments and owned paths.
- Prevent concurrent write ownership of the same files.
- Use role and capability routing instead of assuming one named model is always best.
- Synthesize one coherent owner response rather than exposing raw worker transcripts as the final answer.

#### Durable managed operations

For larger work, an explicitly user-started managed operation persists outside any single chat turn. TQ schedules fresh supervisor/conductor turns against durable state.

The durable operation includes:

- Objective and workspace authority.
- Checklist items and acceptance criteria.
- Owned paths, watched paths, dependencies, and waves.
- Verification requirements and required tools/artifacts.
- Worker receipts and observed workspace effects.
- Review policy and committee reports.
- Repair rounds, convergence state, and completion authority.
- Supervisor leases, time/turn budgets, recovery, and route state.

### Role separation

```text
User / interactive chat
        ↓
Owning orchestrator or conductor
        ↓
Dependency-ready worker wave
        ↓
Server-observed worker receipts
        ↓
Exact verification workers where required
        ↓
Independent reviewer committee
        ↓
Owning conductor continues, repairs, blocks, or approves completion
```

#### Workers

Workers receive bounded assignments, exact ownership, execution mode, and acceptance obligations. They implement or inspect their assigned slice and return structured evidence. A worker cannot grant itself broader authority merely because it has coding capability.

#### Verification runners

Verification is a distinct read-only worker role. It executes an exact supplied command or check once and returns a durable structured receipt. It does not redesign, repair, review, or retry on its own authority.

#### Reviewers

Reviewers are independent and read-only. Current managed-operation policy requires a committee rather than treating one worker's PASS claim as completion. Reviewer profiles include integration, code, receipt, security, advisory, and other focused perspectives.

The integration reviewer checks combined behavior and interfaces between worker branches. The receipt reviewer can judge complete durable evidence without repeating repository inspection or test execution.

Reviewers advise and report findings. They cannot expand the checklist automatically, dispatch repairs, or approve completion.

#### Owning conductor

Only the owning orchestrator/conductor may:

- Accept reviewer suggestions into the durable checklist.
- Transition between work and review phases.
- Dispatch bounded repair work.
- Continue later planned waves after a phase gate.
- Approve final completion after the evidence and reviewer gates pass.

An ordinary chat agent must not accidentally inherit completion authority for a managed operation.

### Evidence freshness

TQ records server-attributed receipts and watches verification boundaries. If a later worker changes an overlapping watched path, the earlier verification is invalidated and must be re-established. This prevents stale PASS evidence from surviving subsequent edits.

### Concurrency behavior

TQ's desired unit of parallelism is a dependency-ready wave:

- Independent workers can launch together up to observed endpoint and resource capacity.
- Dependency-blocked tasks wait.
- Reviewers can be dispatched as a bounded committee batch.
- One final owner resolves contradictions and determines the next durable transition.

The managed supervisor currently enforces a one-worker-wave-per-fresh-turn discipline. This is a correctness and control boundary, but its scheduling overhead and latency should be measured. Agent Rocko may optimize ready-frontier launch and turn acquisition while preserving ownership, receipts, review independence, and exclusive completion authority.

### Fleet team control

TQ also has declarative fleet-team control for planning and applying exact orchestrator, worker, researcher, browser, verification, and reviewer roles against available endpoints. It records ownership and releases only resources created by that team.

### Consolidation requirement

This orchestration is not a temporary TQ feature to discard. It is the starting control architecture for Agent Rocko. Consolidation should:

- Preserve the interactive-chat and durable-operation distinction.
- Preserve conductor, worker, verifier, and reviewer separation.
- Connect scheduling to the shared CPU/GPU/resource broker.
- Reduce worker startup and routing latency.
- Increase safe dependency-frontier parallelism.
- Stream progress into chat without coupling operation survival to the chat connection.
- Allow optional local, authenticated SDK, hosted, and remote-node workers behind the same role contracts.

### Orchestration principle

> Chat is the user's live relationship with Rocko; durable operations are Rocko's continuing work; workers execute bounded ownership; verifiers prove observations; reviewers challenge the result; one conductor remains accountable for completion.

## 16. Master Rocko and dynamic sub-orchestrators

### User vision

Agent Rocko is the persistent master orchestrator the user primarily chats with. Rocko may dynamically create any number of full sub-orchestrators. Each sub-orchestrator can operate independently using the orchestration capabilities being developed in TQ, including its own planning, durable operations, workers, verifiers, reviewers, tools, memory, and completion loop.

The user is not limited to communicating through master Rocko. The user can open and chat directly with any sub-orchestrator.

The user may also create sub-orchestrators independently. Those user-created orchestrators can remain private from Rocko or be made visible later when the user wants Rocko to observe, coordinate, or help.

### Conceptual model

```text
                         User
              ┌──────────┼──────────┐
              │          │          │
          Master       Direct     Direct
          Rocko        chat       chat
              │          │          │
       ┌──────┼──────┐   │          │
       │      │      │   │          │
     Sub-A  Sub-B  Sub-C  Sub-D    Sub-E
       │      │      │     │        │
    workers workers workers workers workers
    verifiers/reviewers inside each orchestrator

Sub-A/B/C: Rocko-created or delegated
Sub-D: user-created and shared with Rocko
Sub-E: user-created and private from Rocko
```

This is not merely a strict parent/child agent tree. It is a graph of durable orchestrator workspaces with explicit ownership, visibility, communication, and control relationships.

### What makes a sub-orchestrator different from a worker

A worker receives one bounded assignment and returns a result. A sub-orchestrator is a durable, directly addressable agent environment with its own:

- Identity and user-facing name.
- Chat thread and direct user relationship.
- Objective, operating instructions, and authority.
- Workspace and artifact scopes.
- Durable operations and recovery state.
- Memory and context policy.
- Model/provider routing policy.
- CPU, GPU, storage, time, token, and spending budgets.
- Tool and capability-pack permissions.
- Ability to launch bounded workers, verifiers, reviewers, and—when permitted—additional sub-orchestrators.
- Inbox, outbox, event stream, and completion state.

Sub-orchestrators can continue working when the user's master chat is idle or disconnected.

### Creation modes

#### Rocko-created delegated orchestrator

Master Rocko creates a sub-orchestrator for a large independent objective. Rocko supplies its contract, authority, resources, visibility, reporting policy, and completion relationship.

#### User-created shared orchestrator

The user creates and chats with a sub-orchestrator directly, then grants Rocko visibility or collaboration rights. Rocko may help coordinate it within the exact granted scope.

#### User-created private orchestrator

The user creates and operates a sub-orchestrator that is not visible to Rocko's intelligence. Infrastructure may still enforce global resource safety, but Rocko must not read its chat, artifacts, objectives, or memory without a later explicit visibility grant.

#### Promoted existing orchestrator

The user can make a previously private or independent orchestrator visible to Rocko. Promotion should publish a bounded, provenance-preserving snapshot rather than silently merging entire chat histories into Rocko's context.

### Visibility and authority grants

Visibility and control are separate permissions. A proposed grant model is:

1. **Private** — Rocko cannot inspect the orchestrator's content or artifacts.
2. **Resource-metadata only** — Rocko can see opaque health, load, and resource reservations but not task content.
3. **Summary visible** — Rocko receives user-approved summaries and status events.
4. **Read visible** — Rocko can inspect selected operation state, messages, and artifacts.
5. **Collaborative** — Rocko can message, advise, and propose work, but cannot change authority or completion state automatically.
6. **Delegated control** — Rocko may steer, pause, resume, allocate resources, and integrate results within the granted contract.

Grants should be explicit, revocable, scoped by data and action, and recorded as durable receipts. Sharing one artifact or summary must not accidentally expose the orchestrator's entire history.

### Direct user chat

Every sub-orchestrator can expose its own direct chat surface. The user should be able to:

- Open it from the Agent Rocko UI.
- See its identity, objective, authority, model, resources, and current state.
- Talk to it without relaying messages through master Rocko.
- Steer, pause, resume, or stop it according to user authority.
- Inspect its workers, verification, reviews, artifacts, and resource use.
- Decide what information is shared back to master Rocko.

Direct chat must not turn the sub-orchestrator into a new conflicting conductor for an already leased transition. User steering should enter its durable inbox and be reconciled at a safe state boundary.

### Communication between orchestrators

Orchestrators should communicate through typed messages, shared artifacts, and durable events rather than by copying unrestricted conversation histories.

Message types may include:

- Assignment or collaboration request.
- Status and progress update.
- Question or clarification request.
- Artifact publication.
- Evidence or verification receipt.
- Blocker or resource request.
- Proposed plan or contract revision.
- Completion packet.
- Cancellation, pause, or recovery event.

Every message should identify sender, recipient, authority, operation, provenance, visibility, and acknowledgment state.

### Master Rocko's role

Master Rocko is the user's primary coordinator, not an automatically omniscient observer. Rocko should:

- Maintain the user's main conversation and high-level objectives.
- Create and contract sub-orchestrators when beneficial.
- Route work to the right orchestrator without duplicating it.
- Observe shared progress without blocking on unrelated work.
- Reconcile shared artifacts and conflicting recommendations.
- Protect global resource and spending budgets.
- Help a user-created orchestrator only after an appropriate visibility/control grant.
- Preserve one accountable integration decision when Rocko owns the parent objective.

### CEO and master-executor interpretation

Agent Rocko is the user's CEO-like master executor: the primary relationship, top-level coordinator, integration authority for objectives entrusted to it, and the place where the user can understand and control the whole permitted operation. Rocko may create, contract, monitor, redirect, and reconcile sub-orchestrators within its granted authority.

The user remains the root authority. CEO responsibility does not make Rocko automatically omniscient or give it irreversible control over every independent orchestrator. Rocko knows every orchestrator the user permits it to discover and knows content or exercises control only at the granted level. This preserves both strong executive coordination and the user's ability to maintain truly independent work.

### Orchestrator capsules

Every master or sub-orchestrator should be represented as a durable, independently controlled **orchestrator capsule**. A capsule owns or names its own:

- Stable identity, user-facing name, origin, parent relationship, and accountable objective.
- Direct chat, system instructions, context construction, and compaction history.
- Private memory and optional project/shared memory views.
- Private workspace, temporary area, artifact namespace, and explicitly mounted shared projects.
- Durable operation queue, inbox/outbox, plans, workers, verifiers, reviewers, and receipts.
- Tool, connector, browser, shell, network, filesystem, and capability-pack policy.
- Secret and provider-session grants obtained through scoped handles rather than copied credentials.
- Model/provider preferences, endpoint affinity, and global-pool leases.
- CPU, RAM, GPU, storage, network, time, token, API-cost, and concurrency budgets.
- Logs, telemetry, incidents, recovery checkpoint, and lifecycle state.

No capsule should rely on unrestricted mutable prompt state, working directories, memory indexes, environment variables, browser profiles, temporary files, or process registries shared with another capsule. Shared infrastructure is allowed; ambiguous ownership is not.

### Isolation levels without unnecessary weight

Strong logical isolation is mandatory. The physical containment level can scale with risk:

1. **Logical capsule** — separate identities, databases/namespaces, context, memory, queues, permissions, budgets, and durable state. This applies to every orchestrator, including idle ones.
2. **Dedicated process capsule** — a separately supervised conductor/execution process with scoped IPC, environment, working directory, handles, and resource group. This should be the normal active boundary when an orchestrator executes tools or long-running work.
3. **Sandbox/container capsule** — a container, stronger OS sandbox, dedicated WSL boundary, or equivalent for untrusted repositories, powerful tools, risky dependencies, or stricter privacy.
4. **Remote-node capsule** — execution on a paired machine with attested capabilities, encrypted transport, data-locality policy, and revocable trust.

Idle orchestrators should reduce to lightweight durable records rather than keeping a model or operating-system process alive. A trusted, low-risk runtime may multiplex lightweight reasoning sessions only if it proves the same identity, context, memory, secret, cancellation, and accounting boundaries. The user can require dedicated-process or stronger isolation for any capsule.

This tiering preserves speed and resource efficiency without weakening the non-negotiable logical boundary.

### Separate visibility, communication, and control axes

A single "shared" switch is too blunt. Permissions should be granted independently along at least these axes:

- Discover that the capsule exists.
- View opaque health and resource usage.
- Receive summaries or selected status events.
- Read selected chat, plans, operations, memory, or artifacts.
- Send messages or collaboration requests.
- Publish information into the capsule's inbox or shared project.
- Assign or delegate bounded objectives.
- Adjust budgets or endpoint eligibility.
- Pause, resume, drain, cancel, restart, or recover execution.
- Change sharing, tools, secrets, or authority.
- Archive, clone, export, or request deletion.

Read permission does not imply message, steering, resource, configuration, or lifecycle authority. Control over one project does not grant access to unrelated private memory. Grants can target one operation, artifact, project, data class, action class, or time window and can be revoked without destroying the capsule.

Rocko can offer understandable presets—**Private**, **Resource-visible**, **Summary-visible**, **Project collaborator**, and **Rocko delegated**—while an advanced inspector exposes the exact permissions behind each preset.

### Safe project and cross-orchestrator sharing

Orchestrators working on the same project should collaborate through an explicit project exchange space, not by merging their private contexts.

A shared project may contain:

- Versioned files and artifacts.
- Published claims, decisions, plans, and constraints.
- Task assignments and ownership records.
- Evidence, reviews, test receipts, and completion packets.
- A bounded shared memory collection with provenance, confidence, author, expiry, and supersession.
- Typed discussion channels or message threads.

Each orchestrator retains private chat, scratch work, private memory, unrelated projects, secret handles, and hidden artifacts. Project membership exposes only the project's published surfaces. An orchestrator explicitly publishes or shares an exact item, revision, summary, or live subscription; it does not leak its whole history.

Cross-orchestrator messages and shared artifacts are treated as external inputs to the recipient. They carry sender identity, provenance, authority, classification, project, operation, and integrity metadata and are still subject to prompt-injection defenses, validation, and recipient policy.

### Leakage-prevention requirements

- Construct each model request only from content authorized for that capsule and operation.
- Namespace or physically separate conversation stores, memory indexes, embeddings, caches, browser profiles, tool state, temporary files, and logs.
- Use a secret broker to issue short-lived scoped handles; never place a global credential vault into orchestrator context.
- Keep provider conversations, KV/prefix caches, authenticated CLI sessions, and tool sessions capsule-scoped unless an explicit qualified sharing contract exists.
- Authenticate IPC and event subscriptions with capsule identity and capability tokens.
- Label every process, job, lease, artifact, and log event with its owning capsule and project scope.
- Prevent a child orchestrator from inheriting permissions, secrets, data, or the right to create descendants beyond the delegating capsule's own authority.
- Enforce filesystem and network policy at the execution boundary, not merely in a prompt.
- Redact or reject private fields before publishing summaries or telemetry into a broader scope.
- Test negative cases where one capsule attempts to discover another's chats, memory, files, secrets, browser state, provider session, jobs, logs, or cached prompts.

The global scheduler may see the minimum metadata needed for safe resource allocation, billing, fairness, and cleanup. Sharing a GPU, loaded model, endpoint, or provider pool never grants access to another capsule's request content or session state.

### Direct user control and UI

The UI should provide an **Orchestrator Control Center** plus a fast switcher available from master chat. It should remain compact at small scale and group/filter cleanly when many capsules exist.

For each capsule the user can see, at the permitted level:

- Identity, objective, owner/creator, parent relationship, project, and isolation level.
- Running, waiting, paused, draining, blocked, recovering, completed, or archived state.
- Current orchestrator model, workers/reviewers, active operation, resources, budgets, and endpoint leases.
- Visibility to Rocko, sibling communication, shared projects, and exact authority grants.
- Attention required, recent decisions, outputs, incidents, and recovery checkpoint.

The selected capsule can expose Chat, Work, Team, Resources, Sharing, Permissions, Evidence, Logs, and Recovery inspectors through progressive disclosure. The user should be able to:

- Chat directly with that orchestrator.
- Pause new admissions while allowing a safe current step to finish.
- Interrupt or cancel a specific operation.
- Drain, stop, restart, recover, archive, clone, or export the capsule.
- Revoke tools, secrets, project mounts, sharing, or Rocko control immediately.
- Move it between isolation levels through a previewed restart/migration.
- Publish selected results to Rocko or another orchestrator.
- Return to master Rocko without losing the capsule's selected context.

Stopping the runtime preserves durable capsule state. Archiving removes it from active scheduling but preserves history. Deletion is a separate, explicit, scope-reviewed operation. A global emergency control may freeze new tool actions and admissions across visible/authorized capsules without erasing work.

When the user speaks directly to a Rocko-supervised sub-orchestrator, the user's instruction has priority within the user's authority. The instruction enters that capsule's durable inbox; Rocko receives only the event or content permitted by the visibility grant. Conflicting steering is surfaced rather than silently resolved through whichever message arrived last.

### Process, failure, and resource isolation

One capsule's crash, infinite loop, memory leak, oversized context, runaway worker fanout, blocked tool, provider cooldown, or corrupted optional dependency must not stop another capsule or master Rocko.

- Supervisors address exact capsule/process identities and never kill by broad name matching.
- CPU/RAM/process/file-handle/I/O/network limits and worker fanout are accounted per capsule and project.
- Provider/API concurrency, tokens, and spending are leased and charged to the requesting capsule.
- Cancellation propagates only through that capsule's owned operation tree unless a shared transaction explicitly spans capsules.
- Recovery restores capsules independently and reconciles shared project transactions by durable identity.
- A quarantined capsule may be inspected or exported without regaining tools, network, secrets, or shared mounts automatically.
- Master Rocko retains protected interactive and control-plane capacity even when a sub-orchestrator is saturated.

### Control principle

> User sovereignty is the root: every orchestrator is a separate controllable capsule, Rocko coordinates only what the user permits, sharing happens through explicit project and message contracts, and common compute never becomes common private context.

### Scale and resource behavior

The user may create an arbitrary logical number of sub-orchestrators. The number executing simultaneously is governed by available models, provider limits, CPU, RAM, GPUs, storage, and configured budgets.

An idle or waiting orchestrator should be lightweight durable state, not a permanently running heavy model process. Rocko can activate execution capacity only when that orchestrator has ready work.

The scheduler should parallelize independent orchestrators while protecting interactive chat and preventing workspace, GPU, provider-rate, and spending conflicts.

### Recovery behavior

Each sub-orchestrator's durable state survives its own, Rocko's, or the distro's restart through the scoped supervision and handoff model in Section 4. After recovery:

- Master Rocko reconciles orchestrator identities and visibility grants.
- Active leases are expired or recovered safely.
- Resource reservations are rebuilt from observed processes and durable records.
- Planned handoffs return to the correct orchestrator inbox.
- Private orchestrator content remains private during recovery.

### Product principle

> Rocko is the master relationship, not the only mind the user may address. Sub-orchestrators are durable independent collaborators whose visibility and control always belong to the user.

## 17. Global execution pool and orchestrator loadouts

### User vision

Every master or sub-orchestrator and all of their workers, verifiers, and reviewers should be able to draw execution capacity from one global pool. Capacity may come from:

- Concurrent sequences on a loaded local vLLM endpoint.
- llama.cpp slots or loaded local model services.
- LM Studio or another OpenAI-compatible local server.
- Hosted API endpoints.
- Authenticated SDK or CLI-backed providers.
- Remote Agent Rocko nodes or externally managed workers.
- Specialized browser, vision, media, verification, or coding runtimes.

The larger and more diverse the available pool, the more likely each ready task can immediately find a qualified open endpoint instead of waiting for one fixed model or process.

### Core distinction

Global capacity and orchestrator policy are separate concepts.

```text
Global execution pool
    = all currently available endpoint capacity

Orchestrator loadout
    = which capacity that orchestrator's roles are allowed and qualified to use

Task lease
    = one bounded claim on an eligible endpoint slot
```

An orchestrator normally does not permanently own an endpoint. It requests a capability for a bounded turn or job, receives a lease on available capacity, executes, and returns the slot to the global pool.

### Endpoint capacity model

Each endpoint should publish a live capacity and capability record containing information such as:

- Provider, transport, model, engine, and build identity.
- Local, hosted, CLI, SDK, or remote-node provenance.
- Supported roles and tool-use capabilities.
- Context and output limits.
- Maximum concurrent sequences or slots.
- Active, reserved, queued, and available slots.
- KV-cache or context-memory pressure where observable.
- Warm/cold state and estimated acquisition time.
- Measured time to first token and generation throughput.
- Health, cooldown, recent failures, and cleanup state.
- Rate limits, token limits, concurrency limits, and reset time.
- Monetary or subscription-backed usage classification.
- Credential and privacy boundary.
- GPU, CPU, RAM, and node placement.
- Current affinity opportunities such as reusable prefix or session state.

A loaded vLLM server with multiple concurrent sequences contributes multiple schedulable turn slots without duplicating the model process for every agent.

### Orchestrator loadouts

Each orchestrator can have a default loadout, with more specific policies for its conductor, workers, verifiers, reviewers, and specialists.

A loadout may define:

- Required and preferred capabilities.
- Preferred model families or providers.
- Local-only, hosted-allowed, or remote-node policies.
- Tool-calling and structured-output requirements.
- Minimum context size and reasoning capability.
- Latency, throughput, quality, and cost priorities.
- Privacy and data-residency constraints.
- Authenticated subscription versus paid-API permissions.
- Allowed fallback and escalation routes.
- Maximum simultaneous helpers.
- Per-turn, operation, and cumulative budgets.
- Reviewer independence requirements.
- Sticky affinity preferences without permanent endpoint ownership.

For example, a coding sub-orchestrator may prefer a strong coding conductor, several fast local coding workers, an exact verification runner, and independent reviewer models. A media orchestrator may instead prefer a planning model, Omni/VME specialists, vision reviewers, and GPU generation workers.

### Scheduling flow

```text
Orchestrator exposes dependency-ready work
        ↓
Each task declares role, capabilities, policy, context, and budget
        ↓
Global scheduler finds every eligible endpoint slot
        ↓
Scheduler scores warm state, latency, quality, affinity, cost, and load
        ↓
Task receives a short bounded lease
        ↓
Execution produces usage, evidence, and health telemetry
        ↓
Lease is released and future routing learns from the result
```

Independent ready tasks from different orchestrators should compete fairly for the pool rather than waiting behind unrelated sequential work.

### Work-conserving fairness

The scheduler should remain work-conserving: qualified capacity should not sit idle while eligible work waits. At the same time, one large sub-orchestrator must not monopolize every endpoint.

Scheduling should consider:

- Protected low-latency capacity for the user's active chats.
- Global and per-orchestrator concurrency budgets.
- Fair queuing across independent orchestrators.
- Priority of recovery-critical and user-steered work.
- Deadline and aging so background work eventually progresses.
- Endpoint specialization and scarcity.
- Provider rate limits and spending authority.
- GPU and host resource pressure behind local endpoints.

Unused quota should be borrowable when no competing work needs it. Hard static partitioning would waste the benefit of a global pool.

### Affinity without hoarding

Some work benefits from returning to the same endpoint because of warm weights, reusable KV/prefix cache, provider conversation state, tool setup, or locality. The scheduler may prefer that affinity, but an idle orchestrator should not hold scarce capacity indefinitely.

Leases should be short-lived and renewable. Longer reservations require explicit justification such as an active long-context turn or stateful native CLI session.

### Provider-specific adapters

Different providers expose capacity differently:

- vLLM publishes concurrent sequence and memory pressure.
- llama.cpp publishes slots and shared model residency.
- LM Studio publishes loaded models and request availability where supported.
- Hosted APIs expose rate, concurrency, token, and spending limits.
- Authenticated CLIs may offer only one safe active session per process unless qualified otherwise.
- Remote nodes publish their own local capacity through the shared broker protocol.

Provider adapters normalize these differences into the common lease contract without pretending their semantics are identical.

### Privacy relationship

Global resource access does not imply global content visibility. A private sub-orchestrator can request an opaque capability lease while the scheduler sees only the metadata necessary for safety, capacity, billing, and routing. Master Rocko does not gain access to the private orchestrator's prompt, memory, or artifacts merely because both use the same endpoint pool.

### Scale principle

> Orchestrators own objectives and policies; the global pool owns capacity; short leases connect qualified work to the fastest suitable open endpoint.

## 18. Elastic external capacity and hardware-scaled local sequences

### User scaling requirement

Agent Rocko must use the same orchestration architecture for very different owners:

- A user with limited local GPU capacity and only a few safe concurrent sequences.
- A user who relies heavily on authenticated CLI, SDK, or hosted endpoints.
- A power user with many high-end GPUs, multiple AI systems or nodes, many loaded models, and potentially hundreds of concurrent sequence slots.

The product must discover and exploit the available scale automatically rather than embedding assumptions about one or two GPUs or a small fixed worker count.

### Capacity classes

#### External or provider-backed capacity

Hosted APIs and authenticated CLI/SDK routes do not consume the user's local model VRAM. They can remain registered as generally available providers and may support substantial concurrency.

They are not literally unlimited or guaranteed to be continuously healthy. Their adapters must track:

- Authentication and session validity.
- Provider concurrency and rate limits.
- Token-per-minute and request-per-minute limits.
- Subscription, fair-use, and paid-API policy boundaries.
- CLI process/session safety and observed parallelism.
- Cooldowns, transient failures, and retry-after signals.
- Cost or usage classification.
- Provider latency and regional/network health.

Rocko should use all permitted qualified capacity aggressively, but must respect provider contracts, explicit user budgets, backpressure, and retry signals.

#### Local resident capacity

A local endpoint consumes finite GPU and host resources. Its safe concurrent capacity depends on more than the number of loaded models:

- Number, type, and topology of GPUs.
- Model weight placement and quantization.
- Available KV-cache capacity.
- Active context lengths and prompt sizes.
- Batch and scheduler configuration.
- Activation and temporary workspace headroom.
- Expected output lengths.
- Desired time-to-first-token and interactive latency.
- Other local generation, rendering, or media workloads.

A loaded vLLM endpoint may advertise many concurrent sequences, while a large-context model on limited VRAM may safely expose only a few. Sequence capacity must be live and dynamic rather than one fixed number stored at installation.

### Sequence slots are not identical

One sequence with a short prompt and small output does not consume the same resources as a long-context agent turn. Endpoint admission should therefore use weighted capacity in addition to a simple slot count.

An endpoint may publish:

- Hard maximum sequences.
- Current running and queued sequences.
- Estimated available KV blocks or context-token budget.
- Maximum batched tokens.
- Estimated prompt and output-token demand for each request.
- Interactive versus throughput-optimized service class.
- Current time-to-first-token and throughput degradation.

Rocko may admit more short tasks while reserving enough capacity for an active long-context conductor or user chat.

### Scale examples

#### Limited local system

```text
Local GPU pool
    1-3 loaded models
    a small number of weighted sequence slots

External pool
    authenticated CLI/SDK routes
    hosted endpoints

Behavior
    keep chat responsive
    use local capacity up to safe limits
    overflow eligible work to external providers
    queue private/local-only work fairly
```

#### Large local laboratory

```text
Local GPU/node pool
    many high-end GPUs
    multiple loaded model replicas and shards
    potentially hundreds of weighted sequence slots

Behavior
    launch wide dependency-ready orchestrator frontiers
    place replicas and shards according to topology
    keep specialized conductor/reviewer capacity warm
    schedule media and model workloads around latency classes
    use hosted or CLI providers when policy or specialization favors them
```

The same task-lease protocol works at both scales. Only live capacity and scheduling decisions change.

### Logical orchestrators versus active sequences

The number of durable orchestrators does not need to equal the number of running model sequences. A user may keep hundreds of orchestrators, projects, or conversations while only a bounded subset has ready execution at one time.

Inactive orchestrators consume lightweight durable storage. When they have ready work, they request leases from the global pool. This prevents a large orchestrator catalog from forcing every model to remain loaded or every orchestrator to own a permanent process.

### Automatic scale discovery

On startup and whenever hardware or providers change, Rocko should discover:

- Local GPUs, nodes, topology, and usable memory.
- Loaded endpoints and sequence capacity.
- Models that can be loaded or replicated safely.
- Hosted and authenticated provider availability.
- Provider limits and current cooldowns.
- Current foreground and reserved workloads.

The scheduler then expands or contracts concurrency without requiring different product modes for small and large users.

### Responsiveness guard

High sequence counts optimize throughput only while batching, KV pressure, CPU tokenization, networking, and output handling remain healthy. Rocko should reduce admission when additional sequences materially harm interactive latency, trigger memory pressure, or increase failures.

The goal is maximum useful concurrency, not the largest displayed sequence number.

### Scaling principle

> Keep every permitted external route ready, expose every safe local sequence, and let live weighted capacity—not hard-coded machine assumptions—determine how wide Rocko can work.

## 19. Evidence-led reconstruction and unified user experience

### User direction

TQ Server, Omni Studio, TTS Server, and Video Maker Editor were developed independently. Each contains substantial working code, operational knowledge, tests, repair history, and qualification evidence. Agent Rocko will nevertheless be rebuilt as one integrated distro and one product.

The current applications should not be described as perfectly proven, nor should their existing connections, internal boundaries, or UI layouts automatically be treated as the best possible final design. The Agent Rocko build has an obligation to preserve what is demonstrably good while detecting and adopting better integration, workflow, performance, reliability, and user-interface designs.

### Reconstruction philosophy

The consolidation is neither a blind merge nor a rewrite that ignores working evidence. It is an evidence-led reconstruction.

```text
Working source + tests + live behavior + repair history
        ↓
Extract explicit capability and behavior contracts
        ↓
Design the unified Agent Rocko architecture
        ↓
Migrate one bounded capability slice
        ↓
Prove parity, preservation, performance, and integration
        ↓
Adopt a better design where evidence supports it
        ↓
Retain traceability and rollback
```

### Authority of existing evidence

For each current application, Rocko should collect and preserve:

- Current source behavior.
- Maintained tests and acceptance scripts.
- Generated API and schema contracts.
- Known-good workflows and outputs.
- Runtime and dependency manifests.
- Model and hardware qualification records.
- Data storage, preservation, and rollback contracts.
- Known failures, limitations, and repair history.
- Performance baselines.
- User-visible workflows and shortcuts.

This evidence forms a migration baseline, not an assertion that every current behavior must remain unchanged.

### Capability migration ledger

Every material capability should receive a migration record with one explicit disposition:

1. **Preserve** — the existing design remains suitable and is migrated with behavioral parity.
2. **Improve** — retain the capability while replacing a weaker integration, workflow, or implementation.
3. **Unify** — consolidate duplicated behavior behind one shared Agent Rocko service or contract.
4. **Isolate as optional pack** — retain specialized behavior without burdening the base installation.
5. **Compatibility mode** — preserve an older API or workflow temporarily while the new contract becomes authoritative.
6. **Retire** — remove only with evidence, migration handling, and explicit product approval.

Each record should identify source files, tests, data effects, APIs, UI surfaces, dependencies, performance, security boundaries, and the replacement acceptance criteria.

### Better ideas during integration

Agent Rocko should actively search for superior designs during reconstruction, including:

- Removing duplicated managers and schedulers.
- Replacing app-specific GPU choices with the shared resource broker.
- Standardizing discovery, authentication, jobs, artifacts, errors, and receipts.
- Using faster internal transports while preserving typed contracts.
- Converting sequential independent work into safe parallel frontiers.
- Replacing fixed paths and ports with portable allocation.
- Consolidating identical dependency and model storage.
- Improving recovery and transactional updates.
- Removing stale compatibility layers after safe migration.

A proposed improvement should state the existing evidence, the limitation being addressed, the new contract, the migration impact, and how superiority will be measured. Change should not be made merely because a new implementation looks cleaner.

### Requalification obligation

Existing passing tests are strong evidence but do not prove the combined distro automatically. Every migrated capability must be requalified in the new environment because Python, dependencies, paths, ports, service topology, authentication, storage, GPU scheduling, and concurrency may have changed.

Qualification should include:

- Functional parity.
- Cross-capability integration.
- Data preservation and recovery.
- Cancellation and cleanup.
- Performance and resource use.
- Optional-pack absence and partial-install behavior.
- Small and large hardware profiles.
- Upgrade, rollback, and restart continuation.
- Served UI behavior where applicable.

### Moving-source handling

The existing applications, especially actively self-building TQ, may continue changing while Agent Rocko is built. Migration work should use identified source snapshots and later reconcile upstream changes deliberately. This prevents an unrecorded moving target while still allowing improvements from ongoing development to flow into Rocko.

### Unified UI obligation

The final Agent Rocko interface should not merely place four existing application interfaces beside one another. Their current layouts preserve useful features but may reflect independent development histories, technical organization, or power-user assumptions rather than the clearest unified workflow.

Agent Rocko should provide one coherent product shell organized around user intent. Candidate primary surfaces include:

- Master Rocko chat.
- Sub-orchestrator switcher and direct chats.
- Operations, workers, reviewers, progress, and evidence.
- Projects and generated artifacts.
- Create workflows spanning image, video, speech, music, and editing.
- Models, providers, capability packs, and authenticated services.
- Global hardware, GPU placement, active loads, and performance.
- Updates, builds, recovery, diagnostics, and storage.

### UI design principles

- Organize around tasks and outcomes rather than historical app boundaries.
- Keep the common path simple and progressively reveal advanced controls.
- Preserve expert visibility into models, placements, routes, logs, and exact contracts.
- Make long-running work non-blocking and resumable.
- Surface first progress quickly and stream meaningful state.
- Use consistent terminology, controls, errors, confirmations, and status semantics.
- Show which orchestrator, provider, model, capability pack, and hardware plan owns an action.
- Allow the user to move naturally between master chat, sub-orchestrator chat, operation evidence, and resulting artifacts.
- Avoid forcing users to understand which historical application originally implemented a capability.
- Test real end-to-end workflows with users rather than treating visual polish as sufficient UX validation.

### Workflow redesign

Existing UI workflows should be mapped before they are changed. For each workflow, the new design should identify:

- User objective and entry point.
- Required decisions and sensible defaults.
- Optional expert controls.
- Cross-service operations hidden behind the workflow.
- Progress, cancellation, recovery, and resume behavior.
- Output destination and next likely action.
- Measured interaction count and latency.
- Accessibility and keyboard behavior.

The goal is not fewer controls at any cost. The goal is less cognitive friction without removing power.

### Preservation and improvement principle

> Treat the four applications as heavily tested sources of truth about what works, not as unquestionable definitions of how Agent Rocko must work. Preserve evidence, improve deliberately, and rebuild the experience as one product.

## 20. Candidate ideas not yet fully developed

These are discussion candidates, not approved implementation requirements.

1. **Unified identity, authority, and secret vault** — Give users, orchestrators, services, and capability packs explicit identities and narrowly scoped credential access without exposing raw secrets to prompts or workers.
2. **Artifact provenance and reproducibility** — Record the model, provider, prompt/input digest, seed, engine, dependency pack, code build, GPU plan, transformations, and source assets behind every important result.
3. **Memory governance** — Define personal, project, orchestrator, shared, and private memory scopes with expiration, contradiction handling, review, export, and deletion.
4. **Supply-chain and pack trust** — Sign capability packs and manifests; track SBOMs, licenses, source revisions, patches, permissions, vulnerabilities, and quarantine status.
5. **Continuous evaluation laboratory** — Maintain user-relevant benchmark suites for models, tools, orchestrators, media quality, latency, and resource cleanup; compare candidates before promotion.
6. **Canary, shadow, and fault-injection modes** — Test new Rocko builds or schedulers on bounded mirrored work, simulate crashes/OOM/provider loss, and prove recovery before general activation.
7. **Unified observability and automatic bottleneck diagnosis** — Trace a request across conductor, workers, providers, GPUs, services, artifacts, and reviews; have Rocko explain exactly why an operation waited or slowed down.
8. **Backup, export, and disaster-recovery drills** — Snapshot durable state independently from replaceable runtimes/models, verify restorations, and support portable export to new hardware.
9. **Offline and degraded operation** — Keep core chat, local tools, projects, recovery, and queued work useful when internet providers or optional services are unavailable.
10. **Third-party capability-pack SDK** — Let developers add engines, tools, UI panels, providers, and hardware adapters through stable contracts without modifying Rocko core.
11. **License and usage-policy awareness** — Track model, dataset, engine, and provider restrictions so Rocko can warn about commercial use, redistribution, attribution, or prohibited workflows.
12. **Cost, power, and thermal policy** — Route according to user priorities for speed, quality, API cost, energy, noise, heat, and battery/utility constraints.
13. **Scheduled and event-driven operations** — Allow durable orchestrators to wake on schedules, filesystem events, provider events, completed builds, new messages, or resource availability.
14. **Notification and attention management** — Give Rocko and sub-orchestrators a unified inbox with urgency, quiet hours, summaries, escalation, and explicit reasons the user is being interrupted.
15. **Multi-user and household/team mode** — Add optional user isolation, shared projects, roles, quotas, approvals, private orchestrators, and audit history without complicating the single-user product.
16. **Secure remote-node federation** — Pair additional machines with mutual identity, encrypted transport, capability attestation, data-locality rules, node health, and revocable trust.
17. **Imports from other harnesses** — Import chats, prompts, skills, tools, MCP configurations, projects, and provider settings into bounded Rocko workspaces with provenance.
18. **Explainable routing and scheduling** — Let the user inspect why Rocko selected a model, endpoint, GPU plan, worker count, reviewer committee, or fallback—and override it when authorized.
19. **Accessibility and internationalization** — Design keyboard, screen-reader, captioning, contrast, localization, speech, and alternative-input support into the unified UI foundation.
20. **Simulation and dry-run planning** — Preview installs, upgrades, GPU placement, costs, file changes, team allocation, and recovery transitions without performing them.

## 21. TQ isolated operations extensions incorporated into Agent Rocko

### Source and maturity

The planning baseline must now include the extension work under:

`E:\linux\template\app\apps\TQ_Server\isolated_side_work`

This directory contains six maintained React/TypeScript shadow products plus a broader operations-dashboard roadmap:

1. Model Meter Dashboard, including routing/fallback and capacity/queue/SLO views.
2. Context & Memory Observatory.
3. Evaluation & Regression Lab.
4. Incident Command Center, including provider-reliability views.
5. Operations Governance Console, including tools, approvals, configuration drift, audit, data governance, and retention.
6. Model Training Workbench.

These are substantial design and implementation assets, not loose sketches. They include typed representative records, reducers and state transitions, UI implementations, production-build configuration, and deterministic tests. However, they are intentionally isolated from the live TQ runtime. Most currently use representative fixtures, action-looking controls are rehearsals or previews, and opening a dashboard must not mutate live state.

The Model Meter is the nearest to a real adapter: its manual, one-shot collector can read bounded operational aggregates from local TQ data in read-only mode, removes content, hashes source identifiers, preserves unknown cost rather than reporting it as zero, and writes an ignored local snapshot atomically. It is still not a continuous production integration. The Model Training Workbench is a future workflow prototype and does not yet provide a trainer, hardware probe, checkpoint execution, conversion pipeline, or model registration.

This maturity distinction must remain visible in the migration ledger. A polished screen or passing fixture test is not evidence that a live backend, authority boundary, failure policy, or recovery path already exists.

### Product disposition

The operations extensions should not ship as six unrelated miniature applications embedded beside the four historical products. Agent Rocko should extract their strongest schemas, state machines, workflows, tests, information architecture, and visual components into one shared Operations Center within the unified product shell.

A candidate task-oriented organization is:

- **Observe** — models, tokens and cost, routes, queues, SLOs, resources, context, memory, and collection health.
- **Evaluate** — fixed suites, baselines, candidates, regressions, promotion readiness, and training qualification.
- **Respond** — incidents, blast radius, timelines, provider health, recovery actions, and rollback status.
- **Govern** — tools, skills, connectors, approvals, changes, drift, data inventory, retention, and audit evidence.
- **Investigate** — global trace search, correlation, replay, durable history, and an operator inbox.

Deep links and expert views should remain available, but users should navigate by intent rather than by the name of the prototype or historical application that supplied the capability. The existing layouts are donor implementations and usability evidence, not a requirement to preserve six separate navigation systems or a particular frontend build framework.

### Core versus optional capability

The following belong in Rocko's base control plane because every installation needs truthful visibility and safe authority boundaries:

- Metering, attribution, queue and capacity visibility.
- Explainable routing and fallback state.
- Context and memory pressure and lifecycle evidence.
- Evaluation records and regression gates.
- Incident, provider, and collector health.
- Tool, approval, change, data, retention, and audit governance.

The Model Training Workbench belongs in the shared shell but its execution stack should be an optional capability pack. A base installation may expose historical records, plans, unavailable-state explanations, and installation choices without downloading trainers, CUDA-specific libraries, conversion tools, datasets, or models. Training execution can then be added, upgraded, rebuilt, disabled, or removed independently.

### Shared backend before dashboard integration

The first shared implementation should be a content-free, authenticated, read-only observability gateway plus an adapter/collector health registry. The gateway should normalize stable event and snapshot contracts from the master orchestrator, sub-orchestrators, workers, reviewers, providers, CLI harnesses, local inference engines, media services, schedulers, GPUs, tools, evaluations, training runs, recovery, and updates.

It should provide:

- Stable request, trace, operation, session, orchestrator, worker, model, route, endpoint, job, artifact, and incident identities.
- Durable history with time and source watermarks rather than treating a streaming connection as the system of record.
- Explicit freshness, completeness, provenance, confidence, and collector-health metadata.
- Correct token semantics for cumulative CLI sessions and other non-request-shaped providers.
- Known, estimated, included, local, and unknown cost states; unknown must never silently become zero.
- Capacity and admission evidence from the global provider/agent pool and the shared GPU/resource broker.
- A correlation path from user request through orchestration, route selection, execution, review, artifacts, and final delivery.
- Bounded queries, retention controls, redaction declarations, and backpressure so observability cannot become a performance or storage trap.

SSE or another stream can provide fast live hints, but clients must reconcile from durable history after disconnects. UI packages should consume the shared contract instead of independently reading production databases or scraping logs. The current Model Meter collector is useful adapter evidence; the preferred end state is a supported API with versioned contracts.

### Observation and control must be separate

Read access does not imply control authority. Live operational actions should be added only after the corresponding read model is trustworthy, and each action must have an independently authorized command contract containing:

- Exact target and scope.
- Current state, proposed diff, expected impact, and risk.
- Required authority and confirmation policy.
- Idempotency key, timeout, cancellation behavior, and conflict handling.
- Progress and durable completion receipt.
- Rollback or recovery plan and an audit link.

Dry runs and rehearsals should remain available. Examples include route simulation, draining an endpoint, pausing admission, changing fallback weights, pruning memory, promoting a model, changing retention, and starting or stopping training. A dashboard must remain side-effect-free until the user executes an explicit, permitted command.

### Privacy and truthfulness invariants

- Aggregate and metadata-first telemetry is the default.
- Raw prompts, completions, memory bodies, tool arguments/results, credentials, and artifact contents remain with their owning subsystem unless the user explicitly opens an authorized evidence view.
- Missing, stale, estimated, partial, and disconnected data must be visually distinct from healthy zero values.
- Content-free identifiers should support correlation without exposing source material.
- Every derived score, forecast, attribution, and readiness gate must expose its inputs and confidence.
- Observability work must have bounded CPU, memory, storage, database, and network budgets so it never steals responsiveness from interactive work.

### Training-workbench integration sequence

When the optional training capability is implemented, use this order:

1. Read-only dataset, recipe, run, checkpoint, evaluation, export, and lineage manifests.
2. An isolated LoRA/QLoRA supervised-fine-tuning driver with explicit device, disk, output, and fleet preflight.
3. Durable run events, metrics, checkpoints, graceful stop, failure cleanup, and resume.
4. Conversion and GGUF quantization through an optional, versioned llama.cpp toolchain.
5. Handoff to the Evaluation Lab for fixed-suite qualification.
6. A separate, confirmed registration and promotion workflow with rollback.

The workbench owns training inputs, recipes, runs, checkpoints, artifacts, and lineage. It must not silently own production model promotion, route weights, or fleet configuration.

### Migration and delivery sequence

1. Snapshot the extension sources and record each view, schema, test, action rehearsal, and visual asset in the capability migration ledger.
2. Classify every item as preserve, improve, unify, optional pack, compatibility mode, or retire.
3. Define normalized, versioned telemetry identities and build the read-only observability gateway and adapter-health registry.
4. Connect the existing shadow surfaces to recorded gateway fixtures, then to live read-only adapters, while proving privacy, bounded load, and stale-data behavior.
5. Recompose the strongest UI pieces into the shared Rocko Operations Center and validate task-based workflows rather than copying the six apps unchanged.
6. Add global search, trace correlation, operator inbox, replay/time-travel investigation, budgets, and notifications.
7. Add live controls one bounded command at a time with authority, audit, dry-run, cancellation, and rollback qualification.
8. Deliver the training execution stack last as an optional capability pack while keeping the common observability and evaluation contracts available in core.

### Acceptance obligations

- The Operations Center remains useful when one, several, or all optional services are absent.
- Opening, filtering, searching, or reconnecting a view cannot change runtime state.
- A user can trace work across Rocko, sub-orchestrators, workers, reviewers, providers, engines, GPUs, and artifacts without exposing private content by default.
- Small installations get low-overhead bounded telemetry; large heterogeneous labs retain the same contract at much higher cardinality and concurrency.
- The UI explains why work waited, which resource or authority blocked it, and what can safely happen next.
- All migrated prototype behavior is requalified against live contracts; fixture and rendered-HTML tests remain useful but are not treated as sufficient production proof.

### Planning principle

> The isolated TQ extensions are the seed of Rocko's unified operational nervous system: preserve their contracts and tested interaction ideas, connect them through one truthful backend, and turn rehearsed controls into live authority only after observation, safety, and recovery are proven.

## 22. Progressive-disclosure UI and detachable live workspaces

### User direction

Agent Rocko must be capable of displaying every useful detail without presenting every detail at once. The current TQ chat area is a strong working reference for rich, readable information presentation even though its overall UI is not yet the final product design.

A new user opening Rocko should immediately understand where to chat, what Rocko is doing, and where results appear. An expert should be able to expose routes, workers, reviewers, tools, logs, models, resources, job documents, and exact evidence without leaving the same coherent interface. Any secondary detail should also be hideable so the application can return to a genuinely minimal chat-first view.

### One information model, several depths

"Display everything" should mean that every important state has an accessible representation, not that all state competes for screen space simultaneously. Each operation should support a consistent depth ladder:

1. **Ambient state** — a small status, progress indicator, badge, or notification that does not interrupt chat.
2. **Readable summary** — the result, decision, warning, artifact, or next action presented directly in the conversation.
3. **Expandable detail** — workers, reviewers, tool calls, route choices, timings, resource use, and evidence revealed inside the relevant chat item.
4. **Contextual inspector** — a resizable side or bottom panel for structured records, properties, logs, lineage, and controls while chat remains visible.
5. **Dedicated workspace** — a full task surface for video editing, media creation, evaluations, training, incidents, governance, or another complex activity.
6. **Detached workspace** — the same live surface in its own native window for another monitor, prolonged observation, or focused work.

The same underlying entity and stable identifier must connect all six depths. Moving from a chat summary to an inspector, full workspace, or detached window must preserve selection, filters, playback position, and task context.

### Default layout and navigation

The default experience should be calm and chat-first:

- Master Rocko chat occupies the primary surface.
- A compact global bar shows only high-value state such as active work, attention needed, resource pressure, and connection health.
- A simple, stable navigation rail exposes Chat, Work, Create, Operations, Projects, and Settings without reproducing historical application boundaries.
- Secondary navigation appears only inside the selected area.
- Details open beside or beneath the user's current context rather than always forcing a page change.
- Every temporary panel has an obvious close, collapse, expand, and detach action.
- The interface remembers user layout preferences per workspace while always offering a one-action return to the default minimal layout.
- Global search, a command palette, breadcrumbs, predictable back behavior, and keyboard navigation make deep features discoverable without crowding the screen.

Rocko may offer saved layouts such as Minimal, Standard, Operations, and Creator, but these are arrangements of the same product rather than different capability modes. No information should become inaccessible merely because a simple layout is active.

### Chat as the universal front door

The TQ chat implementation should be mined for the interaction patterns that already work well. Rocko chat should be able to render:

- Normal conversational text and concise answers.
- Expandable plans, task trees, worker/reviewer activity, and completion evidence.
- Tables, code, diffs, citations, files, images, audio, video, timelines, and other typed artifacts.
- Approvals, choices, warnings, recovery notices, and resumable action cards.
- Live job progress with useful intermediate outputs rather than noisy raw event streams.
- Links that open the exact related inspector or specialist workspace.

Each renderer should have a compact form, an expanded readable form, and a safe fallback representation for unknown extension types. Very large histories, logs, tables, timelines, and media lists must use pagination, virtualization, lazy loading, and bounded live updates so completeness does not damage responsiveness.

### Detachable live video editor

The Video Maker Editor should be available inside Rocko and should also detach into an independent window. The detached editor is not a copied or disconnected application state; it is another live view of the same video job.

A user should be able to:

1. Start or open a video job from chat, a project, or the Create workspace.
2. Open its editor inside the main Rocko window.
3. Detach the editor to another window or monitor without interrupting generation or losing selection.
4. Watch the timeline, scenes, assets, render state, and previews update as Rocko or a sub-orchestrator changes the job.
5. Make an edit in the detached window and see the main application, chat summary, job state, and other authorized viewers update immediately.
6. Close and later reopen either view while the durable job continues and catches up from its last known revision.

### Canonical live job-document contract

The durable video job JSON should be a versioned, portable representation of the project, but multiple windows and agents should not directly race to overwrite a file. A Job Document service should own serialization and coordinate changes.

The contract should include:

- A stable job identifier, schema version, monotonically increasing revision, and timestamps.
- Declarative timeline, scene, asset, audio, caption, effect, generation, and render state.
- References to artifacts by stable identity rather than fragile temporary paths.
- Atomic snapshot writes plus an append-only change/event history sufficient for recovery and catch-up.
- Commands or JSON Patch-style mutations with expected-revision checks, idempotency keys, author identity, and conflict results.
- Explicit transient versus durable fields so high-frequency playback state does not continually rewrite the project document.
- Schema migrations, validation, backups, and recovery of the last known-good revision.

The main window, detached editor, Rocko, and authorized sub-orchestrators subscribe to job events through the internal API using SSE, WebSocket, or an equivalent local stream. After a disconnect, a client requests changes since its last revision or reloads the latest snapshot; it never assumes the live stream itself is durable history.

External file edits, if supported, should pass through a watched import/validation path and become normal revisions. They must not bypass conflict detection or allow a half-written JSON file to become canonical state.

### Live-update behavior

- Coalesce high-frequency progress events so the editor feels live without rerendering the entire timeline or saturating CPU.
- Update only affected scenes, tracks, assets, and status regions.
- Preserve the user's selection, scroll, zoom, and playback position when unrelated job revisions arrive.
- Distinguish another actor's accepted durable edit from provisional generation progress.
- Show authorship and conflicts clearly when a user and an agent edit the same element.
- Allow the user to pause agent-authored structural changes while retaining safe background generation and observation.
- Keep rendering and generation jobs alive independently from the lifetime of any UI window.
- Display disconnected, catching-up, stale, conflicted, and recovered states honestly.

### General detachable-workspace architecture

Video editing is the first important use case, but detachment should be a reusable shell capability rather than a one-off exception. Operations dashboards, logs, training monitors, media previews, artifact comparisons, and sub-orchestrator chats may later use the same window-host contract.

Each detached window should receive a scoped route and entity identity, use the same authenticated internal APIs and shared component system, register its presence with the main shell, and reconnect independently after a UI or Rocko restart. Closing a window closes only that view unless the user explicitly requests cancellation of the underlying job.

### Usability and performance acceptance

- A first-time user can start chatting and find active work without understanding Rocko's internal architecture.
- The minimal layout contains no mandatory diagnostic clutter.
- Any important status can be reached from its chat item or global indicator in a small, predictable number of actions.
- Expanding detail never destroys the user's current conversational or workspace context.
- The UI remains responsive with many concurrent orchestrators, events, artifacts, and long histories.
- Hidden panels stop expensive rendering and reduce subscriptions while retaining only the lightweight state needed for badges and alerts.
- Detached windows neither duplicate large in-memory datasets unnecessarily nor cause a second backend job to start.
- Layout, accessibility, focus, keyboard behavior, scaling, and multi-monitor restoration are tested as product behavior, not treated as visual polish.

### Design principle

> Rocko should feel simple because complexity is revealed at the moment it becomes useful, not because capability or evidence has been removed. Chat is the front door, inspectors reveal depth, dedicated workspaces enable serious work, and detachable windows let live jobs remain visible wherever the user needs them.

## 23. Adaptive hardware, model, and endpoint fleet UI

### User direction

Agent Rocko must serve users with no GPU, one modest GPU, several consumer GPUs, or racks containing dozens of heterogeneous accelerators. The interface and resource model must scale across that entire range without creating separate products or assuming a particular vendor, topology, memory size, or installation style.

The same requirement applies to models and endpoints. A user may have no local model loaded and rely on hosted or CLI providers, or may have many model replicas, local engines, remote machines, authenticated SDK sessions, and hosted endpoints available concurrently. All must remain understandable and navigable.

### Absence is a valid configuration

On a machine with no detected GPU:

- GPU-specific controls should collapse into a concise capability status rather than occupy empty primary navigation.
- Rocko should clearly present CPU-compatible engines, hosted providers, CLI harnesses, and remote nodes that remain usable.
- Workflows should explain when a requested capability requires an optional accelerator or remote route and offer valid alternatives.
- No warning should imply that Rocko itself is broken merely because local GPU acceleration is unavailable.

The application shell, chat, orchestration, projects, tools, governance, and remote-provider workflows must remain first-class without local GPUs.

### Fleet hierarchy

Large installations should be represented through a stable hierarchy instead of a flat collection of device cards:

```text
Fleet
  Host or remote node
    Accelerator group / topology
      Physical device
        Allocation or model placement
          Active sequences and jobs
```

The fleet overview should initially show aggregate capacity, available capacity, health, pressure, active models, queued demand, and important exceptions. Users can progressively expand a host, topology group, device, placement, or sequence without losing the overview.

Useful grouping dimensions include:

- Local versus remote.
- Host, rack, or user-defined pool.
- Vendor and backend such as CUDA, ROCm, Intel, Apple, CPU, or another accelerator type.
- Device model, VRAM class, capabilities, interconnect, and topology affinity.
- Healthy, degraded, draining, unavailable, quarantined, or maintenance state.
- Free, reserved, shared, saturated, fragmented, or memory-pressured capacity.
- Interactive, background, media, training, evaluation, or user-defined workload class.

Rocko should provide sensible automatic groups while allowing tags and saved views. Hardware identity remains stable even when presentation groups change.

### Scalable presentation

One through a few devices may be shown as detailed cards. Larger fleets should automatically favor compact tables, grouped summaries, topology maps, or heatmaps with virtualization. The UI should not render hundreds of heavy live components merely because the fleet exists.

Every fleet surface should support:

- Search, sort, filter, grouping, and saved views.
- Expand-all only within a bounded group, never as an accidental global performance hazard.
- Sticky identity columns and consistent units.
- Clear totals that distinguish physical VRAM, allocatable VRAM, reserved memory, loaded weights, KV/cache pressure, and genuinely free capacity.
- Exception-first summaries so failures, thermal limits, memory pressure, imbalance, and stranded capacity are visible without inspecting every device.
- Multi-select and scoped bulk actions with previews, exact targets, confirmation, progress, cancellation, and receipts.
- A quick path from any device or placement to its jobs, models, orchestrators, logs, and incidents.

Hidden groups should reduce high-frequency UI subscriptions. Their compact summaries and alert counts may remain live, while detailed metrics load only when visible or explicitly monitored.

### Separate model identity, loaded placement, and endpoint

The UI and backend contracts must not treat a model name, a loaded runtime instance, and an endpoint as the same object:

- **Model definition** — identity, family, revision, format, quantization, capabilities, provenance, and storage location.
- **Deployment or placement** — one loaded instance or distributed placement across devices/nodes, including engine, tensor/pipeline strategy, memory allocation, context limit, and lifecycle state.
- **Endpoint** — an addressable route with protocol, authentication scope, health, limits, queue, pricing, and supported operations.
- **Replica or sequence capacity** — the concurrent work admitted by a placement or endpoint.
- **Routing alias/pool** — a logical capability target composed from eligible endpoints and placements.

This separation lets one model have multiple local replicas, a distributed multi-GPU placement, and several hosted endpoints without appearing as unrelated duplicates or one misleading row.

### Model and endpoint explorer

The default explorer should group by logical model or capability and summarize:

- Available placements and endpoints.
- Local, LAN/remote, CLI, SDK-login, and hosted origin.
- Ready, loading, warming, busy, throttled, degraded, offline, or intentionally disabled state.
- Aggregate and per-route concurrency, queue depth, context limits, throughput, latency, and failure rate.
- Known, estimated, included, local, and unknown cost.
- Current GPU/node placement and distributed-load topology where relevant.
- Which orchestrators or workload classes may use the route.

From that summary, the user can expand to replicas, devices, current sequences, recent failures, exact limits, and routing reasons. Filters should include capability, model family, provider, location, readiness, cost class, context size, modality, privacy boundary, and workload eligibility.

The explorer should offer compact list/table, grouped, and topology views. A large deployment must not force the user to horizontally scan an endless row of provider or model cards.

### Global-pool visibility

Because Rocko and all authorized sub-orchestrators draw from shared capacity, the UI should show both global state and scoped state:

- Total available capacity and admitted work across the installation.
- Capacity reserved for interactive work, a project, an orchestrator, or a workload class.
- Which routes are globally eligible and which are excluded by policy, health, data locality, permissions, or task requirements.
- Fair-share, priority, backpressure, cooldown, and quota effects.
- Why a task selected an endpoint, waited, fell back, or was rejected.
- Expected versus actual placement for distributed local models.

Views may be filtered to one orchestrator or project, but the shared-pool reality must remain accessible so a local view never falsely suggests that capacity is idle.

### Responsive layout and accessibility

The same information architecture should adapt to laptop screens, large monitors, multi-monitor creator setups, touch, keyboard, and assistive technology:

- Layout density changes presentation, not data meaning or control availability.
- Panels wrap, collapse, dock, or detach without overlapping essential content.
- Tables provide accessible alternatives to color-only heatmaps and topology diagrams.
- Zoom and OS scaling do not clip controls or create unusable fixed-size canvases.
- User-selected density, units, columns, groupings, and layouts persist by workspace.
- A reset restores a clean, comprehensible layout immediately.

### Performance and correctness obligations

- Fleet discovery and metric collection must be asynchronous, incremental, and bounded; a slow or offline device cannot freeze the interface.
- Lists, tables, timelines, and charts must virtualize and downsample when cardinality is high.
- Metrics use stable device, deployment, endpoint, and route identities so sorting or rediscovery does not scramble rows.
- Aggregate values expose freshness and partial-data status; missing devices cannot silently disappear from totals.
- Live updates are coalesced, and only materially changed visible elements rerender.
- The UI remains crisp during device discovery, model loading, endpoint churn, and hundreds of concurrent sequences.
- Zero-, one-, mixed-small-fleet, and rack-scale configurations are explicit acceptance-test profiles.

### Design principle

> Rocko should show the smallest useful summary first, aggregate repeated resources, highlight exceptions, and preserve one-click drill-down to exact models, endpoints, placements, GPUs, and workloads. The interface must feel equally intentional with zero GPUs or dozens of them.

## 24. Unified external ingress and managed internal service ports

### Concern

TQ Server, Omni Studio, TTS Server, Video Maker Editor, local inference engines, and optional capability packs currently expose or start APIs on different ports. That is understandable for independently developed applications and remains useful during migration, but publishing every listener directly would become chaotic in a unified product. Remote clients would need to know which service owns which port, fixed ports would collide, firewall and authentication rules would multiply, restarts could invalidate configuration, and implementation details would become permanent public contracts.

### Decision

Agent Rocko should present one stable, authenticated external address per host or installation. Internally, services may continue using separate processes, Unix-domain sockets, named pipes, or dynamically assigned loopback ports. A Rocko ingress gateway and capability registry resolve public requests to the correct internal service.

```text
Remote client / LAN application / local compatibility client
                         |
       one stable Rocko HTTPS/WebSocket address
                         |
       authentication, policy, discovery, routing
                         |
        +----------------+----------------+
        |                |                |
    TQ/Rocko          Omni/TTS          VME/media
    services          engines           services
        |                |                |
        +------ managed internal transports ------+
```

The gateway is the public front door, not the owner of every capability. It validates, authenticates, routes, streams, and observes requests while the owning service retains its exact behavior, lifecycle, and data.

### Public API surface

The public surface should provide:

- One configurable hostname/address and a small, stable port set.
- TLS for non-loopback access.
- Capability, model, endpoint, health, version, and schema discovery.
- A versioned native Rocko API for jobs, orchestration, media, artifacts, operations, and advanced capabilities.
- Compatibility namespaces such as an OpenAI-compatible model API where the underlying semantics can be represented truthfully.
- Streaming chat, events, audio, progress, and other incremental results without forced buffering.
- Consistent authentication, authorization scopes, quotas, rate limits, errors, cancellation, idempotency, and receipts.

A compatibility API must not flatten away important Omni GPU placement, TTS controls, video-job semantics, or orchestrator authority. Clients needing the full feature set use the native capability contract discovered through Rocko.

### Internal port and listener authority

A single supervisor/service registry should own internal listener allocation. Each running service instance registers:

- Stable service, capability, and instance identities.
- Contract and schema versions.
- Transport type and current internal address.
- Process, environment, build, and optional-pack identity.
- Liveness, readiness, draining, and dependency state.
- Lease/heartbeat expiry and restart generation.
- Supported routes, streaming modes, limits, and resource placement.

Fixed legacy ports may remain temporarily behind compatibility bindings, but new internal services should prefer collision-free allocation or local sockets. A listener lease is reserved before process launch, committed when readiness succeeds, and released after verified shutdown. Stale registrations are expired and reconciled against actual processes rather than trusted indefinitely.

Internal HTTP services bind to loopback or a private service network by default. They must not silently bind to every network interface. Direct external publication is an explicit advanced action with its own authentication, risk explanation, firewall state, health, and revocation control.

### Remote-machine experience

A remote machine needing intelligence should normally configure one Rocko address and credential or complete a secure pairing flow. It can then discover permitted models and capabilities instead of receiving a handwritten list of service ports.

For multi-node installations, each machine should run one node gateway or paired node agent. The master control plane sees that node's advertised capabilities and capacity through the secure federation contract; it does not require dozens of independently exposed backend ports. Mutual authentication, revocable node identity, scoped permissions, data-locality policy, and encrypted transport are required.

The UI should present friendly endpoint identities, capabilities, models, locations, health, and access policy. Raw host/port information belongs in an expandable advanced networking inspector, not in the primary model picker.

### Avoiding a gateway bottleneck

One public address must not mean one serialized execution lane. The gateway should route many requests concurrently and remain a thin control and streaming layer:

- Use asynchronous streaming and connection pooling to backends.
- Preserve backpressure and cancellation end to end.
- Route requests directly to eligible replicas after policy and capacity selection.
- Do not deserialize and re-encode large media or model files unnecessarily.
- Move large artifacts through shared content-addressed storage, ranged transfer, or authorized direct data-plane channels.
- Cache bounded discovery/schema data with explicit freshness while never caching private responses accidentally.
- Use circuit breakers, deadlines, admission control, and per-backend health so one stalled service cannot exhaust the gateway.
- Scale gateway workers independently when measured concurrency requires it while retaining one logical address.

If measurement proves that a large LAN media transfer or specialized protocol suffers materially through the gateway, Rocko may issue a short-lived, scoped direct data-plane address or token after authorization. Discovery, authority, auditing, and job control still begin at the stable Rocko ingress.

### Restart, update, and recovery behavior

- Internal service ports or sockets may change across restart without changing the public address.
- A replacement backend can warm and become ready before the registry atomically shifts new traffic to it.
- Existing streams either drain, resume by durable job/event identity, or fail with an actionable recovery receipt.
- The recovery executable and supervisor restore the gateway, registry, and required services in dependency order.
- Optional services appear and disappear through capability discovery; clients do not retain dead hard-coded routes.
- Port collisions, unauthorized external binds, stale listeners, and readiness failures are visible in System Doctor and the Operations Center.

### Migration path

1. Inventory every current route, bind address, port, authentication method, streaming behavior, and external consumer.
2. Preserve current APIs behind internal adapters and generate exact route contracts.
3. Introduce the registry and managed listener allocation without changing public behavior.
4. Add one authenticated Rocko ingress with discovery and proxy the existing endpoints behind stable namespaces.
5. Migrate UI, agents, and remote clients from hard-coded ports to capability discovery.
6. Retain explicit compatibility listeners only for real consumers, with deprecation evidence and user-controlled removal.
7. Requalify concurrency, first-token latency, streaming, large artifact transfer, restart, failover, and security before making the gateway the default external path.

### Design principle

> Many internal services are healthy architecture; many user-managed public ports are not. Rocko should expose one stable door, discover and route every installed capability behind it, and keep direct backend publication exceptional, explicit, and reversible.

## 25. Open-source agent-harness competitive watchlist

### Purpose and review date

Agent Rocko should be built against a maintained competitive watchlist rather than a vague goal to be better than other harnesses. Popularity is only an adoption signal, not proof of quality. Rocko should reproduce representative user journeys, measure them with the Evaluation & Regression Lab, and identify where each competitor is genuinely excellent.

This initial shortlist was reviewed on 2026-08-14 from official project repositories. Project status, licensing, activity, and product direction must be refreshed before a major Rocko milestone.

### Primary watchlist

| Project | Why Rocko should study it | Rocko benchmark target |
|---|---|---|
| [OpenClaw](https://github.com/openclaw/openclaw) | Extremely visible open personal-assistant ecosystem, own-data positioning, cross-platform/messaging use, and gateway model. | Beat its first-run assistant experience, persistent personal operation, channel reach, deployment clarity, safety, and recovery while adding Rocko's deeper local compute and creator stack. |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | Self-improving personal agent with learned skills, persistent memory, multiple model routes, messaging, and deployment from small servers to clusters. | Beat its learning loop, memory usefulness, skill creation, portability, self-maintenance, and always-available interaction with stronger evidence, rollback, privacy scopes, and heterogeneous resource orchestration. |
| [pi](https://github.com/badlogic/pi-mono) | Deliberately compact terminal coding harness with multi-model sessions, mid-session switching, extensions, skills, branching/compaction, event streaming, and an embeddable SDK. | Match its simplicity, startup speed, session ergonomics, extension quality, and SDK composability while scaling to richer UI, durable orchestration, recovery, and multimodal work. |
| [OpenCode](https://github.com/anomalyco/opencode) | Very widely adopted open-source coding agent with a polished multi-model terminal experience and broad ecosystem. | Beat its interaction speed, provider choice, coding reliability, terminal ergonomics, configuration, and extension story without making Rocko's larger product feel heavier. |
| [Codex CLI](https://github.com/openai/codex) | High-profile Apache-licensed local coding agent with ChatGPT-plan login, API operation, sandbox/approval design, SDK integration, and a performance-oriented Rust core. | Match or exceed coding quality, patch safety, tool execution, latency, resumability, approvals, SDK embedding, and logged-in usage integration. |
| [Gemini CLI](https://github.com/google-gemini/gemini-cli) | Popular Apache-licensed terminal agent with Google account/model integration, MCP, extensions, and a large open ecosystem. | Beat onboarding, long-context work, extension discovery, provider flexibility, reliability under quotas, and transparent authenticated-usage routing. |
| [OpenHands](https://github.com/All-Hands-AI/OpenHands) | Major autonomous software-development platform spanning an agent SDK, CLI, local UI, sandboxed execution, and hosted/self-hosted operation. | Beat long-running repository-task success, environment isolation, observability, intervention, recovery, evaluation, and local-to-large-scale deployment. |
| [Cline](https://github.com/cline/cline) | Large open coding-agent ecosystem spanning IDE extension, CLI, SDK, headless automation, tools, approvals, and messaging connections. | Beat in-editor usability, change review, checkpoints, provider choice, headless automation, context efficiency, and user control. |
| [goose](https://github.com/aaif-goose/goose) | Linux Foundation/AAIF general-purpose agent with native desktop, CLI, API, broad model-provider support, MCP extensions, and a Rust implementation. | Beat portability, native responsiveness, extension interoperability, provider breadth, and the transition between desktop, CLI, API, and general non-coding work. |
| [Open Interpreter](https://github.com/openinterpreter/openinterpreter) | General computer/coding agent focused on open and lower-cost models, harness emulation, native sandboxing, ACP/Codex compatibility, skills, hooks, MCP, and computer use. | Beat computer-use breadth, local-model effectiveness, sandbox clarity, harness adaptability, and multimodal task completion while providing stronger orchestration and durable job state. |
| [Aider](https://github.com/Aider-AI/aider) | Mature, popular terminal pair programmer known for git-centered workflow, repository awareness, model choice, and practical benchmark discipline. | Beat edit quality, repository mapping, diff ergonomics, commit hygiene, latency/cost visibility, and measurable coding performance. |
| [Agent Zero](https://github.com/agent0ai/agent-zero) | Popular general-purpose personal-agent framework with delegated/hierarchical agent behavior and a user-facing web experience. | Beat dynamic sub-orchestration, transparency, authority isolation, intervention, memory, deployment, and end-to-end task reliability. |
| [Qwen Code](https://github.com/QwenLM/qwen-code) | Open terminal agent with memory, skills, subagents, agent teams, MCP, daemon/multi-client operation, multi-protocol providers, and local-model support. | Beat automatic team formation, shared endpoint use, daemon reliability, local-model routing, multi-client visibility, and model/harness qualification. |
| [Prime Agent](https://github.com/PrimeIntellect-ai/prime-agent) | Self-improving coding and research agent with a persistent programmatic workspace, retained child agents, daemon-backed sessions, reconnectable clients, executable skills, bounded autonomous work, and supplemental harness refinement. | Match its low-friction persistent work, retained-agent ergonomics, reconnect behavior, headless protocol, and on-demand skills while improving execution safety, heterogeneous-model routing, resource governance, evidence, rollback, searchable history, multimodal work, and transactional self-building. |
| [Continue](https://github.com/continuedev/continue) | Open developer-agent tooling with editor history and a current focus on source-controlled AI checks enforced in CI. | Beat reusable policy/check definitions, CI evidence, reviewer quality, repository configuration, editor integration, and promotion gating. |

### Secondary and historical references

- [Roo Code](https://github.com/RooCodeInc/Roo-Code) is no longer an active primary competitor because its official repository was archived in May 2026, but its modes, customization, and multi-agent/editor presentation remain valuable UX evidence.
- [Trae Agent](https://github.com/bytedance/trae-agent) is a useful research and evaluation reference for modular software-agent architecture, trajectory recording, and test-time scaling.
- Orchestration frameworks such as LangGraph, AutoGen, CrewAI, and similar libraries should be tracked in a separate implementation-framework watchlist. They may inform Rocko internals but are not direct substitutes for a complete end-user harness.
- Closed or source-available leaders should be benchmarked separately where their public behavior can be evaluated lawfully. Open source is the filter for this initial list, not the limit of Rocko's competitive awareness.

### Prime Agent assimilation priorities

Prime Agent was reviewed from its official repository and architecture
documentation on 2026-08-22. Its MIT license permits reuse, but Rocko should
adopt the valuable behavior through Rocko's own contracts rather than make the
repository a required runtime dependency.

The highest-value ideas are:

1. **Generation-aware client reconnection.** Define one transport-neutral
   connection contract for native UI, CLI, API, Canvas, automation, and
   detachable workspaces. Initial snapshots and replacement snapshots carry a
   generation and monotonic event cursor. Clients reject duplicate and retired
   events, request bounded replay after a disconnect, and fall back to an
   authoritative snapshot when replay is unavailable. Snapshot replacement
   must explicitly remove stale UI state.
2. **A persistent typed control workspace.** Keep large working data, parsed
   results, task handles, and reusable transformations outside the model prompt.
   Unlike an unrestricted opaque notebook, Rocko's workspace must be
   checkpointable, provenance-bearing, resource-bounded, cancelable, and
   reconstructable after failure. Strong agents may receive a programmable
   interface; auxiliary or weaker models receive narrow typed operations and
   must not be forced to author Python or large JSON structures.
3. **Retained child-agent handles and mailboxes.** A successful admission
   returns a durable child identity immediately. Results arrive through typed
   messages and artifacts rather than blocking the spawn call. Parents can
   inspect, message, retain, cancel, or release children across turns and
   compaction. Rocko extends this with deadlines, leases, ownership,
   visibility grants, backpressure, evidence receipts, and verified recovery.
4. **Candidate-based harness refinement.** The immutable core prompt and
   authority rules are never rewritten by an ordinary model turn. Lessons from
   trajectories may propose small supplemental prompt, memory, routing, skill,
   or subagent-specification deltas. Every delta retains provenance, is tested
   against successful and failed episodes, receives independent review, and is
   versioned, disableable, supersedable, and rollbackable before it becomes
   trusted.
5. **Executable skills with progressive disclosure.** Startup context contains
   only qualified skill metadata. Full instructions, references, scripts, and
   typed callable interfaces load on demand. Rocko improves the pattern with
   immutable dependency locks, compatibility ranges, declared permissions and
   resources, isolated environments where necessary, evaluation evidence, and
   hot loading that cannot mutate unrelated runtimes.
6. **One headless command and event model.** Prompt, steer, follow-up, abort,
   images, configuration changes, session operations, agent messages, and live
   events use the same versioned semantic contract regardless of transport.
   JSONL can be one adapter; it is not the canonical storage format or the only
   public transport.
7. **Detach and reattach ergonomics.** Closing a client does not silently kill
   an authorized durable operation. Rocko's existing guardian, capsule
   supervisor, checkpoint, immutable-build, and rollback design remains the
   stronger ownership model; the useful addition is a simple, reliable user
   experience for discovering and reattaching to running or saved work.

Rocko should deliberately improve on several Prime Agent choices:

- Do not expose unrestricted persistent Python as the only useful model tool.
- Do not leave worker or workload concurrency effectively unbounded; use
  resource authority, admission limits, and protected interactive capacity.
- Do not install executable skills editably into one shared mutable kernel
  environment.
- Do not use line-oriented transcript files as the sole multi-gigabyte history
  and search architecture; preserve canonical events plus bounded indexed
  projections.
- Do not permit automatic harness refinement to bypass qualification,
  authority, deployment, or rollback gates.
- Do not let worker-led recovery create competing supervisors or ambiguous
  ownership; the Windows guardian and capsule supervisor remain authoritative.

The implementation order is connection snapshots and event cursors first,
then the typed control workspace, retained-agent mailboxes, and finally
candidate refinement. This order lets every later feature inherit reliable
observation, reconnection, evidence, and recovery instead of retrofitting them.

### User-directed competitive capability assimilation

The watchlist feeds the self-aware capability loop defined in Section 2. A user should be able to give an instruction such as:

> Open harness Y added capability X. Study how it helps users and build a Rocko-native version into Agent Rocko.

Rocko then creates a durable **capability assimilation** operation:

1. Resolve the exact project, release, capability, user-visible workflow, and available primary evidence.
2. Inspect Rocko's capability graph to determine whether the behavior is absent, partially present, or already implemented differently.
3. Separate the useful product idea from one competitor's particular UI, architecture, code, branding, and assumptions.
4. Review license, provenance, patents where relevant, dependencies, security, privacy, and supply-chain implications before reusing any implementation material.
5. Write a Rocko-native requirement and acceptance benchmark that states the user outcome and how success will be measured.
6. Choose preserve, extend, unify, optional pack, compatibility adapter, or new core capability as the integration disposition.
7. Build the change in an isolated candidate version without mutating the running healthy installation.
8. Run functional, regression, performance, resource, security, UI, recovery, and competitor-comparison evaluations appropriate to the change.
9. Present the implementation, evidence, risks, new dependencies, permissions, and rollback plan for user-authorized promotion.
10. Promote transactionally, ask the recovery executable to restart the exact candidate when necessary, verify after restart, and resume the original conversation and objective.
11. Add the new capability, contracts, tests, source ownership, and maintenance obligations to Rocko's self-knowledge graph and competitive ledger.

Rocko may monitor releases or suggest potentially valuable competitor ideas when the user enables that behavior, but discovery alone never authorizes self-modification. The user controls whether an idea becomes a proposal and whether a qualified candidate is promoted.

"Build it into Rocko" does not mean blindly copying another repository. A behavior may be reimplemented, adapted through a compatible API, installed as an optional pack, or derived from properly licensed code. The resulting capability must fit Rocko's unified contracts, UI, authority model, portability, performance doctrine, and recovery guarantees.

This loop should also allow Rocko to conclude that an apparent competitor feature is unsuitable, already covered, legally incompatible, unsafe, slower, or inferior for Rocko's users. In that case Rocko reports the evidence and proposes a better native outcome rather than adding complexity merely to match a checklist.

### Common benchmark suite

Rocko should not claim to beat a project based on feature count. Each comparison should use fixed, reproducible workflows and record quality, latency, cost, user effort, failures, recovery, and resource cleanup.

At minimum, benchmark:

1. First install, provider login, local model connection, and first successful task.
2. Small edit, multi-file refactor, unfamiliar-repository diagnosis, test repair, and long autonomous build.
3. Session resume, branch/fork, context compaction, memory recall, and interruption/steering.
4. Tool, skill, MCP, plugin, custom-provider, and SDK extension creation.
5. Parallel workers, reviewers, sub-orchestrators, cancellation, failure recovery, and continuation after restart.
6. Hosted, authenticated-subscription, CLI, LAN, and local-model routing under quota or endpoint failure.
7. Zero-GPU, single modest GPU, heterogeneous multi-GPU, and large-fleet operation.
8. Image, audio, speech, video, browser, computer-use, and cross-modal project workflows.
9. Approval quality, sandboxing, secret isolation, audit receipts, rollback, and destructive-action prevention.
10. Idle resource use, launch time, first-token time, UI responsiveness, sustained throughput, memory growth, cache cleanup, and update/repair behavior.
11. New-user task completion and expert discoverability with the UI in minimal and fully expanded layouts.
12. Self-inspection, self-build proposal, isolated qualification, transactional update, recovery-executable restart, and exact continuation.

Every competitor run should record the exact harness revision, model, provider, prompt/task fixture, machine, permissions, configuration, retries, and human interventions. Model quality must not be mistaken for harness quality: where possible, compare harnesses on the same model and compare Rocko's routing advantage separately.

### Competitive doctrine

Rocko's intended differentiator is the combination, executed well:

- A personal master orchestrator plus dynamically created full sub-orchestrators.
- Global use of local models, distributed heterogeneous GPUs, hosted APIs, CLI harnesses, and authenticated SDK/subscription routes.
- First-class speech, audio, image, video, editing, browser, computer-use, coding, and artifact workflows.
- Progressive, detachable UI that is simple initially and fully inspectable when expanded.
- Self-knowledge, self-building, transactional updates, repair, native recovery, and durable continuation.
- Optional, independently updateable capability packs rather than a mandatory monolithic AI environment.
- Evidence, evaluation, governance, observability, and rollback built into the product rather than added after failure.

Breadth alone will not make Rocko win. Its common chat, coding, tool-use, installation, provider setup, and session workflows must be at least as fast and polished as the focused competitors before the broader orchestration and media capabilities count as an advantage.

### Competitive principle

> Study what users love in every leading harness, test Rocko against the same real work, and win on measured usefulness, speed, quality, control, recovery, and scale—not on the length of a feature list.

## 26. Omni operational evidence and finished-media enhancement roadmap

### Planning sources and authority

The Agent Rocko planning baseline now includes:

- `E:\linux\template\app\apps\Omni_Studio\reports\omni-studio-after-operation-report-2026-08-14.md`
- `E:\linux\template\app\apps\Omni_Studio\reports\omni_future_enhacers.md`

The after-operation report is a high-value migration ledger from a multi-day live qualification campaign. It records proven APIs, saved workflows, exact resource behavior, successful media, failures, negative controls, cleanup, and recovery. Its exact route counts, commits, installed models, timings, GPU indices, available VRAM, blockers, and runtime state are dated evidence, not evergreen truth. Rocko must re-read current source and requalify the migrated system rather than assuming the snapshot remains current.

The future-enhancers report is a design proposal grounded in the same live campaign. Its hybrid direction is adopted into Rocko planning: predictable model-free media finishing should work without ComfyUI or a GPU, while learned restoration and enhancement should use optional, qualified GPU workflows.

### Preserve Omni's evidence vocabulary

Rocko should preserve four explicit capability confidence states:

- **Verified** — a bounded live operation completed; its actual output was retrieved, technically inspected, and, where relevant, visually reviewed or listened to; cleanup was confirmed.
- **Qualified with limits** — the path works, but a hardware, quality, license, scale, environment, or repeatability boundary remains visible.
- **Blocked** — analysis or execution established a real incompatibility or capacity limit that must not be bypassed.
- **Deferred** — a plausible path or candidate exists, but no live support claim is made.

Catalog discovery, installation, process readiness, model residency, request acceptance, persisted output, structural integrity, and subjective quality are distinct states. A downloaded model, ready process, queued prompt, job identifier, or structurally valid file alone does not prove a usable capability.

This confidence vocabulary should be shared by Rocko's capability registry, UI, model explorer, workflow library, Evaluation Lab, and self-building promotion system.

### Multi-GPU and execution distinctions to preserve

The Omni campaign proves why Rocko must not expose one misleading "use all GPUs" switch. The shared resource broker and UI must keep these strategies separate:

1. **Single-device execution** — place a complete workload on one GPU when it fits; this is often fastest and least fragile.
2. **Component placement** — assign independent model, encoder, VAE, audio, or other workflow components to different devices while they may coexist.
3. **Staged execution** — run memory-heavy stages sequentially, return bounded CPU or storage intermediates, and enforce unload boundaries before the next stage.
4. **Layer/module/expert sharding** — divide one compatible checkpoint across devices using an engine-specific plan.
5. **Independent parallel workers** — pin separate engines or replicas to different devices and schedule concurrent jobs.
6. **Explicit CPU offload** — use bounded host memory deliberately; never treat CPU, swap, or page cache as invisible spare VRAM.

Stable physical GPU UUIDs or equivalent hardware identities must be persisted. `cuda:N` and other runtime indices are process-local mappings and must be resolved after every boot and inside every worker. A saved workflow stores intent and policy, not assumed runtime indices.

Analysis should avoid loading weights, account for current free VRAM rather than nominal totals, identify foreign compute use, include host RAM/cgroup budgets, and return hard blockers. Rocko must recalculate the plan immediately before execution because a previously valid client plan can become stale. Static weight fit is insufficient for activation-heavy image/video workloads; resolution, frames, duration, attention behavior, cache, LoRAs, and simultaneously resident components affect admission.

Using every GPU is an available strategy, not an optimization requirement. Rocko should prefer the smallest safe placement that meets the user's speed, quality, and concurrency policy, and use additional devices when measurement or capacity requires them.

### Control-plane survival and resource cleanup

Omni demonstrated that a job may fit GPU memory yet exhaust host mapping, socket buffers, file descriptors, process creation, or control-plane responsiveness. Rocko must therefore reserve CPU, RAM, handles, I/O, and network headroom for the master orchestrator, gateway, cancellation, monitoring, and recovery.

Heavy workloads should run in identifiable resource groups or equivalent OS containment. Resource admission and cleanup should share the same locking/lease authority so a new workload cannot start while its group's cache is being reclaimed.

Rocko should distinguish:

- Process RSS and anonymous model memory.
- Engine/node caches owned by a live process.
- GPU allocations and allocator reserves.
- Reclaimable file-backed checkpoint page cache.
- Swap and actual memory pressure.
- Durable models, workflows, projects, and outputs that must survive cleanup.

Reclaimable operating-system cache is not automatically a memory leak. Rocko must not globally drop caches as routine cleanup. It should unload or stop the exact owner for process-held state and use scoped cache reclamation only after the final workload in that resource group has exited. Hard release must be verified from process, device, and resource-group state rather than inferred from a successful `/free`-style response.

### Job, timeout, and lifecycle normalization

Omni's present APIs contain both genuinely asynchronous jobs and synchronous inference calls that still persist output under job-shaped identifiers. During migration, Rocko should preserve compatibility but expose one normalized operation contract to orchestrators and UI clients:

- Accepted operation identity and exact owner.
- Synchronous, streaming, or asynchronous execution mode.
- Durable state and progress when available.
- Cancellation and timeout semantics.
- Persisted outputs and content-addressed artifact references.
- Final receipt, failure classification, and cleanup state.

A client timeout means unknown state, not automatic failure. Before retrying, Rocko inspects the exact operation, queue, worker, or service. This prevents duplicate cold loads, downloads, generation jobs, and destructive retries.

### Preserve reusable Omni assets

The migration ledger should explicitly inventory and preserve, improve, or retire:

- Typed API schemas and the complete route-family inventory.
- Capability-confidence documentation.
- Analyze-before-load and run-time placement contracts.
- Domain skills and token-safe API clients.
- Saved API-format workflows and their separate GPU policies.
- Rights-safe test fixtures and cross-tool workflow fixtures.
- Model recipes, exact revisions, manifests, and license restrictions.
- Successful output evidence and perceptual-review records.
- Negative controls, known-bad configurations, and do-not-repeat safety cases.
- Atomic install, extension snapshot, publish, and rollback behavior.
- Durable process records and validated adoption/recovery behavior.
- Media metadata, byte-range playback, provenance, related artifacts, and integrity probes.

UI-format workflow examples are not automatically executable API graphs. Rocko must preserve semantic conversion and validation boundaries rather than inventing a generic transformation that silently loses subgraphs, widgets, or model-specific conditioning.

### Unified finished-media processing service

Agent Rocko should expose a shared finished-media processing capability used by Creator workflows, Omni generation, TTS outputs, and the detachable Video Maker Editor. Omni's existing composer and FFmpeg knowledge are the starting implementation evidence, but the final service belongs to the unified Rocko capability model rather than being duplicated independently inside Omni and VME.

The service should remain useful with no GPU and with ComfyUI stopped. It should accept stable media-library or project-artifact identities, run with bounded CPU and I/O, and write a new immutable output plus a readable manifest of every transformation.

Native audio finishing should include:

- Single-clip trim, fades, gain, and format conversion.
- Target-LUFS normalization and a true-peak ceiling.
- Limiting, compression, EQ, and high-pass/low-pass filtering.
- Resampling, channel conversion, and bit-depth selection.
- Conservative model-free denoise where dependable.
- General time stretch with explicit pitch policy.
- Multi-segment composition and crossfades using the same contract.

Native video/media finishing should include:

- Extracting audio from video.
- Replacing, adding, or normalizing an audio track.
- Remuxing without unnecessary video re-encoding.
- Frame-rate conversion and conventional resolution scaling.
- Bounded sharpening, denoising, color adjustment, and stabilization where the qualified FFmpeg build supports them.
- Exact codec/container selection, synchronization validation, persisted output, and a processing manifest.

The service should support preview/dry-run estimates, cancellation, progress, temporary-space budgeting, input preservation, and recovery after restart. Rocko and VME should submit edits through the same durable job-document and artifact contracts described in Section 22 so detached editor views update live as processing results arrive.

### Optional learned enhancement packs

GPU-driven restoration is a separate optional capability family. Candidate technologies mentioned in the Omni report include audio super-resolution and restoration, speech cleanup, SeedVR2-style video restoration, Real-ESRGAN-style image/frame upscaling, RIFE/FILM-style interpolation, wavelet color correction, and face restoration.

These are research candidates, not installed or supported Rocko capabilities. A catalog listing is only discovery. Before a pack can be advertised, Rocko must:

1. Resolve exact code, model, license, and dependency identities.
2. Install transactionally into its optional environment and managed model store.
3. Construct or preserve an executable typed workflow.
4. Analyze device and host placement without loading weights.
5. Run short, representative, rights-safe inputs first.
6. Compare original and processed outputs technically and perceptually.
7. Measure time, CPU, RAM, VRAM, I/O, file size, resolution, frame rate, codec, and audio/video synchronization.
8. Check speech intelligibility, musical damage, temporal flicker, warping, scene cuts, color shifts, faces, and identity preservation as appropriate.
9. Persist provenance and exact settings.
10. Verify model unload, process cleanup, and rollback.

Generative transformation must never be mislabeled as lossless cleanup, conventional mastering, or faithful restoration. The UI must explain when an operation may alter identity, composition, motion, timing, voice, or timbre.

### Enhancement delivery order

1. Shared native single-clip audio normalization, gain, limiting, resampling, and manifests.
2. Native video audio extraction, replacement, normalization, and remuxing shared with VME.
3. Native compression, EQ, filtering, fades, time stretch, and conservative denoising.
4. Conventional video scaling, frame-rate conversion, and qualified model-free finishing.
5. A qualified music-oriented learned restoration pack.
6. A separately qualified speech-restoration pack.
7. A conventional image/frame upscale baseline with temporal-consistency evaluation.
8. A temporally aware video-restoration pack.
9. Qualified interpolation, color-correction, and optional face-restoration finishing stages.

Native dependable operations come first because they help every user, require no model download, work on CPU-only machines, and provide baselines against which learned enhancement can be judged.

### Cross-capability workflow requirement

Rocko should preserve Omni's demonstrated cross-tool principle: success upstream does not imply success downstream. Speech-to-music, audio-driven portrait, image-to-video, first/last-frame guidance, long-form composition, editor finishing, and other chains require independent dependency, placement, authority, artifact, and quality checks at every stage.

Each stage should consume immutable artifact references, produce its own receipt and provenance, and allow resume from the last verified boundary instead of rerunning the entire chain after failure.

### Acceptance obligations

- Current source and runtime state are checked before any operation; the dated campaign is not treated as live state.
- Every advertised media capability has a tested API path, a retrieved real output, cleanup evidence, and an honest confidence grade.
- CPU-only users retain dependable finishing and remote-provider workflows.
- Multi-GPU users gain measured placement, staging, sharding, or parallelism without conflating the mechanisms.
- A GPU-fit plan can still be blocked by host/control-plane pressure.
- Known-bad recipes remain machine-readable negative controls and are not rediscovered through repeated failures.
- The shared UI distinguishes installed, ready, loaded, running, persisted, verified, limited, blocked, and deferred states.
- Native finishing and optional AI enhancement use common jobs, artifacts, manifests, provenance, cancellation, and recovery contracts.
- The Operations Center can explain why a workflow was blocked, where resources were used, what remains resident, and what cleanup occurred.

### Planning principle

> Treat the Omni campaign as operational evidence, not frozen architecture: preserve its hard-won distinctions, migrate its proven contracts and assets, requalify every live claim, and build Rocko's media finishing from dependable CPU operations outward to optional learned enhancement.

## 27. Shared model-engine substrate for Omni, TTS, and future packs

### User observation and decision

Many Omni operating methods also apply to TTS Server because both systems discover and download model assets, construct specialized dependency environments, start model-owning worker processes, select CPU/GPU devices, load and unload weights, execute long operations, persist media, report progress, and reclaim resources.

This is confirmed by the current TTS evidence. TTS already has per-engine worker processes, model load/unload and scale operations, dry runs, device discovery, selected-file downloads, per-engine overrides, atomic job manifests, recovery, cancellation, chunk reruns, artifact references, SSE job streams, exact process-group shutdown, GPU-state refresh before load, and app-scoped cache cleanup without VM-wide cache dropping.

Agent Rocko should unify this duplicated infrastructure behind a shared **model-engine substrate**. It should not merge every engine into one process, one Python environment, one inference schema, or one universal loader.

### Shared substrate services

The following should be implemented once and consumed through typed adapters:

1. **Capability and engine registry** — installed, supported, ready, limited, blocked, and deferred capabilities with exact pack/build identities.
2. **Model and asset registry** — model definitions, revisions, files, formats, quantization, licenses, provenance, storage, integrity, compatibility, and aliases.
3. **Transactional acquisition manager** — searchable sources, selected-file or snapshot downloads, resume, cancellation, staging, partial-shard detection, checksums, atomic publication, and rollback.
4. **Environment/pack manager** — immutable qualified dependency environments, build receipts, updates, compatibility, repair, rollback, and optional removal.
5. **Resource broker** — current devices, stable identities, VRAM/RAM/CPU/I/O constraints, foreign use, reservations, leases, placement, concurrency, and control-plane headroom.
6. **Worker supervisor** — spawn, adoption, liveness, readiness, load, warm reuse, drain, unload, restart, termination, quarantine, and exact cleanup.
7. **Durable operation manager** — synchronous, streaming, and asynchronous execution normalized into operation identity, progress, cancellation, timeout, recovery, and receipts.
8. **Artifact and media service** — content identities, immutable outputs, manifests, provenance, integrity, byte-range playback, related artifacts, retention, and projects.
9. **Observability and governance** — metrics, resource attribution, logs, traces, failures, authority, approvals, destructive actions, and audit history.
10. **Unified ingress and discovery** — one external Rocko API with compatibility adapters to the existing Omni and TTS contracts during migration.

Each shared service must be usable by a CPU-only pack, a single-GPU worker, a distributed model, independent GPU replicas, a hosted endpoint adapter, or a future engine not yet known to Rocko.

### Engine adapter contract

Every Omni, TTS, local-LLM, training, or future media engine should provide a bounded adapter declaring:

- Engine and capability identities, versions, modalities, licenses, and trust level.
- Required environment and exact model/asset manifests.
- Supported devices, precisions, quantizations, placement modes, and offload behavior.
- Analyze/preflight logic that does not load weights.
- Worker launch, health, readiness, load, unload, cancel, and shutdown commands.
- Typed inference or workflow schemas without discarding engine-specific controls.
- Streaming, synchronous, and asynchronous behavior.
- Expected output types and technical validation probes.
- Warm-reuse policy, idle policy, hard-release boundary, and cleanup verification.
- Known blockers, unsafe recipes, and qualification fixtures.

The shared substrate owns lifecycle and common policy. The adapter owns the truthful translation to the engine. Rocko must never pretend an engine supports cancellation, sharding, streaming, or hard unload merely because the common interface has those concepts.

### Shared state machine

Omni and TTS should expose the same lifecycle vocabulary even when their internal endpoints differ:

```text
Not installed
    -> Installing / updating
    -> Installed and verified
    -> Worker starting
    -> Process live
    -> Engine ready
    -> Model loading
    -> Model loaded / warm
    -> Operation accepted
    -> Running / streaming
    -> Output persisted
    -> Output technically verified
    -> Output quality reviewed, where required
    -> Draining
    -> Model unloaded
    -> Worker stopped
```

Failure, cancellation, blocked, stale, quarantined, and unknown-after-timeout are explicit branches. UI clients and orchestrators should consume this common vocabulary rather than infer readiness from a port, PID, job ID, or downloaded directory.

### Shared acquisition and storage behavior

Model installation should use a common transaction even when an adapter selects different Hugging Face files or repository layouts:

1. Resolve exact source, revision, files, license, expected size, and required environment.
2. Check already-present content-addressed blobs and qualified compatible snapshots.
3. Reserve disk and temporary space.
4. Download into a sibling staging area with progress and cancellation.
5. Detect empty, partial, missing-shard, unexpected, or corrupt files.
6. Verify integrity and adapter-specific layout.
7. Publish atomically and write a durable manifest/receipt.
8. Preserve the prior version until qualification succeeds.

Omni, TTS, local LLM engines, and training packs should share immutable model blobs and wheel/source caches where identity and compatibility match. They may expose pack-specific directory layouts through manifests, guarded links, or mount views. Sharing storage does not imply sharing a mutable virtual environment or a loaded process.

### Resource and worker policy

TTS commonly benefits from one complete engine worker per device and from parallel replicas more than from splitting one voice model across GPUs. Omni additionally needs component placement, staged workflows, and compatible single-model sharding. The shared broker must expose all mechanisms without forcing every adapter to implement all of them.

- Prefer one safe device when the engine fits and additional GPUs do not improve the measured objective.
- Use separate TTS/ASR workers on different devices for throughput and concurrent voices/jobs.
- Permit sharding only when the exact engine/checkpoint combination is qualified.
- Refresh current capacity immediately before load.
- Serialize conflicting cold loads per constrained device while allowing independent safe loads in parallel.
- Reserve host/control-plane resources in addition to device memory.
- Reuse warm workers for bounded batches when useful, then unload or stop according to user policy and pressure.
- Retire or quarantine poisoned workers after engine failures that make reuse unsafe.
- Verify hard release using process and device state.

### TTS-specific behavior that remains specialized

TTS adapters and UI retain ownership of:

- Voice and speaker libraries, reference audio, transcripts, and consent/provenance.
- Language, pronunciation, phoneme, SSML, speaker, and engine-specific generation controls.
- Long-text chunking, boundary smoothing, partial regeneration, and durable chunk editing.
- Low-latency audio streaming and first-audio latency.
- Sample rate, channels, waveform integrity, loudness, clipping, and format validation.
- ASR/Whisper verification, word timing, captions, and SRT generation.
- Real-time factor, voice consistency, intelligibility, prosody, pronunciation, and speaker-similarity evaluation.

These should use shared jobs, artifacts, workers, resources, and manifests, but they must not be flattened into generic Omni workflow fields.

### Omni-specific behavior that remains specialized

Omni adapters retain ownership of:

- Comfy API-graph semantics, templates, nodes, custom-node requirements, and workflow transformation.
- Component placement versus staged unload boundaries.
- Image/video activation estimates and spatial-temporal constraints.
- Model-specific conditioning, samplers, VAEs, encoders, LoRAs, and bridge nodes.
- Perceptual image, video, music, and sound-effect qualification.

These use the same acquisition, resource, worker, operation, artifact, and observability services without forcing TTS to understand Comfy graphs.

### Unified user experience

The Models and Engines UI should show Omni and TTS resources through the same expandable organization:

- Capability and engine.
- Installed asset revision and environment.
- Available devices and eligible placement modes.
- Worker/process state and loaded model state.
- Active operations, queues, warm replicas, and resource use.
- Update, repair, load, unload, scale, and remove actions with exact scope.
- Confidence, limitations, licenses, provenance, and qualification date.

A user may filter to Speech, Transcription, Music, Sound Effects, Image, Video, Multimodal, LLM, Training, or another modality, but the lifecycle and safety language remains consistent. Advanced engine-specific controls appear only after the user opens that engine or workflow.

### Migration sequence

1. Map Omni and TTS model, worker, job, artifact, and setup schemas side by side.
2. Define stable common identities and lifecycle states without changing existing source behavior.
3. Wrap both current APIs with adapters and contract tests.
4. Introduce shared asset manifests and acquisition receipts while retaining current storage compatibility.
5. Move resource leases, worker supervision, operations, and artifact indexing behind shared interfaces one bounded slice at a time.
6. Point the unified Rocko UI and orchestrators at the common capability contracts.
7. Remove duplicated managers only after behavioral parity, failure recovery, performance, and rollback are demonstrated.
8. Keep app-specific compatibility APIs as long as real clients require them.

### Acceptance obligations

- An Omni or TTS engine can be absent without breaking the shared substrate or UI.
- Existing advanced fields survive adapter translation.
- Installation, loading, inference, persistence, and cleanup remain separate observable states.
- Sharing infrastructure does not couple engine crashes, Python dependencies, or update schedules.
- Model and cache deduplication never creates ambiguous ownership or unsafe deletion.
- A timeout cannot cause an automatic duplicate synthesis or generation job.
- Zero-GPU, one-GPU, multi-GPU, and remote-only configurations use the same contracts.
- Common operations become faster and easier to maintain while engine-specific quality remains independently testable.

### Design principle

> Unify the machinery around the models, not the model implementations themselves. Omni and TTS should share acquisition, resources, workers, jobs, artifacts, observability, and lifecycle truth while retaining specialized adapters, dependencies, controls, and qualification.

## 28. Unified Media Library, Canvas playback, and Video Editor insertion

### User direction

Agent Rocko should provide a first-class Media Library tab where the user can find and play media from any Rocko workflow and see, beside that media, which model and parameters created it. The same media should work on Canvas and be insertable into the Video Maker Editor through its project/timeline API. When Rocko or an authorized orchestrator updates the project, both the embedded and detached editor views should update live.

This should unify and extend existing evidence rather than start from nothing:

- TQ already has a content-addressed artifact store and Canvas artifact viewer.
- Omni's Media Library already demonstrates range-aware playback, readable adjacent manifests, provenance, related files, integrity, collections, and metadata.
- VME already owns the versioned project/timeline contract, media library behavior, render process, and optimistic concurrency through project change tokens.

### One artifact identity across every surface

Every imported or generated media item should receive one stable Rocko artifact identity. Canvas nodes, chat cards, Media Library entries, project media-bin records, timeline clips, outputs, and provenance views reference that identity or an exact immutable revision; they do not copy large media merely to move it between UI surfaces.

```text
Generation / import / render job
              |
              v
      Rocko artifact + manifest
        /          |          \
   Media Library  Canvas   VME Project API
       player      node      media bin/timeline
```

Originals remain immutable. A trim, enhancement, transcode, edit, composite, or render creates a derivative artifact linked to its parents. Project and Canvas references remain stable, and the lineage graph explains how the current result was produced.

### Media Library tab

The Media Library should be a primary product tab with progressive disclosure:

- Grid, compact list, and grouped/project views.
- Search by name, prompt text when authorized, tags, notes, project, model, engine, provider, orchestrator, date, modality, dimensions, duration, confidence, and status.
- Filters for image, video, audio, speech, music, sound effects, captions, project media, renders, and readable supporting documents.
- Collections, favorites/pins, recent items, generated/imported/rendered origin, and related media.
- Virtualized results, lazy thumbnails, and bounded background metadata work at large scale.

Selecting an item opens a player/preview and an adjacent inspector. The initial inspector is concise; exact generation and technical data are expandable rather than permanently crowding playback.

### Playback and readable-media behavior

- Images support fit, zoom, pan, pixel dimensions, alpha/background inspection, and full-resolution opening.
- Audio supports play/pause, seeking, waveform, duration, volume, speed, loop, and optional transcript/captions.
- Video supports seeking, frame stepping, speed, volume, loop, captions, picture-in-picture, and fullscreen.
- JSON, Markdown, text, logs, CSV, YAML, TOML, manifests, and caption files receive bounded readable previews when useful beside media.
- Unsupported or damaged media receives an honest fallback with technical information, download/open options, and integrity state rather than an empty player.

Playback should use HTTP byte ranges or an equivalent seekable local transport. Large originals are never loaded wholly into the UI process. Rocko may generate content-addressed thumbnails, waveforms, poster frames, or playback proxies in the background while retaining the exact original for editing and export.

### Model, parameters, and provenance inspector

Generation metadata must be captured when the operation runs; Rocko should not attempt to reconstruct it later from filenames. Where applicable, the inspector should expose:

- Artifact identity, hash/integrity, media type, size, dimensions, duration, frame rate, sample rate, channels, codec, and container.
- Source job, operation, project, orchestrator capsule, worker, endpoint, provider, and timestamps.
- Model family, exact model/repository revision, format, quantization, engine, engine build, environment/capability-pack build, and loaded placement.
- User-facing parameters plus an expandable exact normalized request/parameter manifest.
- Prompt, negative prompt, seed, sampler/scheduler, steps, CFG/guidance, LoRAs/adapters, resolution, frames, duration, and other modality-specific controls when present.
- Input/reference artifacts, transformations, finishing stages, parent/child lineage, and render/project revision.
- GPU/resource plan, execution time, cost/billing classification, confidence grade, limitations, license, and verification evidence where recorded.

Unknown, unavailable, private, estimated, inherited, imported, and not-applicable fields are distinct. Imported media should say that no generation model is associated with it instead of showing misleading blank or zero parameters. Prompts, reference material, or sensitive provenance obey capsule/project visibility and may appear redacted until the user opens an authorized view.

The user can copy or export a reproducibility manifest, reuse compatible parameters in a new generation, compare two artifacts and their settings, or ask Rocko to explain why their outputs differ.

### Canvas integration

Canvas should evolve from an artifact viewer into a flexible visual working surface while continuing to reference the same artifact store.

The user or an authorized orchestrator can:

- Send a Media Library item to an existing or new Canvas.
- Drag an item from the library to Canvas.
- Open playable audio/video directly in a Canvas media node or its inspector.
- Connect source, generation, derivative, review, and project nodes to visualize lineage or workflow.
- Open the exact Media Library inspector from a Canvas node.
- Publish generated chat artifacts to Canvas without duplicating their bytes.

Canvas layout, annotations, connections, and presentation state are separate from immutable media content. Updating a Canvas node's selected artifact revision does not overwrite the artifact itself.

### Video Maker Editor project and timeline insertion

VME remains the owner of project and timeline editing semantics. Rocko, Canvas, Media Library, chat, and sub-orchestrators insert or modify media by calling the typed VME Project API and timeline commands; they do not edit project JSON files directly.

A normal insertion flow is:

1. Select an artifact in chat, Canvas, or Media Library.
2. Choose **Add to Video Project**, then select or create the target project.
3. Fetch the current project identity, schema version, revision/change token, media-bin state, and timeline context.
4. Register the stable artifact reference in the project's media bin if it is not already present.
5. Preview the proposed timeline command: target sequence, track, insertion time, duration policy, trim, layer/order, and any required proxy or conversion.
6. Submit the command with the expected project change token and an idempotency identity.
7. Receive the new project revision, affected entities, event/receipt, and rollback or inverse command when supported.
8. Update the main and detached editor views through the project event stream.

If another user action or agent changes the project first, optimistic concurrency rejects or rebases the stale command explicitly. Rocko reloads the current revision and presents the conflict; it never overwrites a newer timeline silently.

An authorized generation operation may create a placeholder media-bin or timeline item linked to a durable job. As previews and final artifacts arrive, the Project API advances that item to exact artifact revisions. This provides the live self-updating editor behavior while keeping provisional output, final media, and project edits distinguishable.

### Live project and detached-window synchronization

The main Rocko window, Canvas, Media Library, embedded editor, and detached editor subscribe to artifact and project events with revision watermarks. They update only affected items and preserve playback position, timeline selection, zoom, scroll, and unsaved local interaction state where safe.

After disconnect or restart, each client requests changes since its last acknowledged revision or reloads the latest project snapshot. Streams are fast notification paths, not the durable source of truth.

When Rocko or a visible sub-orchestrator updates a project, the UI identifies the actor, operation, changed clips/assets, and revision. The user can pause agent-authored structural changes without preventing safe background generation or media observation.

### Media ownership, retention, and deletion

- Projects, Canvas, chats, operations, and derived artifacts hold explicit references to media.
- Deletion previews every known reference and distinguishes removing a view/link from deleting the underlying artifact.
- Pinned, project-used, active-job, or recovery-required artifacts are protected from automatic cleanup.
- Derived previews, thumbnails, waveforms, and proxies are replaceable caches with bounded retention.
- Originals, manifests, project revisions, and user-approved outputs follow durable retention and backup policy.
- External files may remain externally owned through a validated reference or be imported intentionally; the UI makes ownership clear.

### Performance and acceptance obligations

- Opening the Media Library does not scan every file or probe every large asset synchronously.
- Lists and grids remain responsive with large collections through indexes, pagination/virtualization, and incremental metadata.
- Playback seeking works through range-aware transport, and long media does not consume UI RAM proportional to file size.
- A playable item shows its model and important parameters beside it in one action, with the exact manifest available through expansion.
- The same artifact opens consistently from chat, Canvas, Media Library, lineage, project media bin, or timeline.
- Adding media through the Project API updates the embedded and detached editor without restarting generation, rendering, or the application.
- Project conflicts, missing files, stale proxies, private manifests, unsupported codecs, and failed integrity checks are visible and recoverable.
- Every modifying API operation has exact authority, scope, idempotency, expected revision, receipt, and audit provenance.

### Design principle

> Generate or import media once, identify and describe it truthfully, play it anywhere, place it on Canvas without copying it, and edit it through VME's versioned Project API so every view stays live, reproducible, and consistent.

## 29. Omni/TTS UI convergence and creator-chat ownership

### User assessment

Omni Studio represents substantial progress toward exposing many powerful capabilities without looking like an overwhelming monster. Its current interface is valuable design evidence and should be studied carefully rather than discarded. It is not assumed to be the final Agent Rocko layout, particularly once the much broader dedicated TTS Server surface is integrated.

The combined product has an explicit usability obligation: adding TTS engines, voices, transcription, jobs, projects, audio tools, media workflows, and model management must not turn Omni's improved interface into a dense union of both applications' tabs.

### Do not concatenate application interfaces

The Rocko UI should organize creator features by user outcome, not by historical application or backend service. A candidate top-level structure remains:

- **Chat** — master Rocko, sub-orchestrator switcher, work, and evidence.
- **Create** — image, video, speech, music, sound effects, enhancement, and advanced workflows.
- **Media** — unified Media Library, playback, manifests, provenance, Canvas, and lineage.
- **Projects** — creator projects, VME projects/timelines, collections, and deliverables.
- **Operations** — jobs, models, engines, GPUs, queues, incidents, evaluations, and governance.
- **Settings** — providers, capability packs, storage, permissions, updates, recovery, and advanced configuration.

Omni, TTS Server, VME, ComfyUI, ACE-Step, MOSS, Whisper, and individual model names should appear where technically useful, but they should not dictate primary navigation. A user who wants speech should enter Speech Studio rather than first decide which historical server owns the engine.

### Natural progressive discovery

Each creator workspace should open with a small, outcome-focused form and clear defaults. Additional capability unfolds in consistent layers:

1. Essential input and a sensible quality/speed choice.
2. Recent or recommended models/voices/workflows.
3. Optional references, style, timing, and output choices.
4. Advanced engine-specific parameters.
5. Exact placement, environment, model, logs, manifests, and diagnostics.

Advanced capability must be discoverable without being permanently visible. Use consistent **More controls**, inspector, command-palette, search, and capability-browser patterns rather than unrelated expansion behavior in every tool.

Optional capabilities that are absent should not leave empty dashboards or broken controls. Search and capability discovery can reveal them with an explanation and explicit install action. Frequently used engines, voices, workflows, and panels can be pinned; the user can always reset to a clean layout.

### Unified Speech Studio

The dedicated TTS Server should donate its strongest general and library-specific behavior to one Rocko Speech Studio. Omni's current TTS and multimodal speech engines become additional providers inside that same workspace rather than a competing second TTS product.

General TTS capabilities to preserve and unify include:

- Engine capability/schema discovery and valid engine-specific controls.
- Voice/speaker library, reference audio, transcripts, preview, metadata, rename, and safe deletion.
- Text, language, pronunciation, reference text, cloning/style, and output-format workflows.
- Dry-run/preflight, device choice, worker readiness, load/unload, warm reuse, and scale.
- Synchronous, streaming, and asynchronous synthesis through the shared operation contract.
- Long-text chunking, chunk editing/rerun, recovery, stitching, manifests, and project outputs.
- Whisper/ASR verification, word timing, captions/SRT, and transcription.
- Audio editing, playback, artifacts, logs, diagnostics, cleanup, and retention.

Library-specific TTS adapters retain their exact supported voices, modes, parameters, dependencies, models, device restrictions, licensing, quality checks, and failure behavior. A common UI schema can present shared fields, but it must never send unsupported generic knobs to an engine or hide advanced parameters that materially affect quality.

Omni MOSS-TTS, Qwen/MiniCPM speech paths, and dedicated TTS Server engines must be inventoried side by side. Each receives a migration disposition: preserve, improve, unify behind one adapter, share model storage, retain as experimental, block honestly, or retire with evidence. The existence of speech in Omni is not justification for deleting the dedicated TTS capability set.

### Suggested Speech Studio experience

The default view can ask for text, voice, language, and an intent such as Fast Preview, Balanced, Expressive, Clone/Reference, or Long Form. Rocko selects a qualified eligible engine or explains why none is available. The user can pin a specific engine or open the exact parameters.

Nearby but secondary surfaces include:

- Voices.
- Long-form/chunks.
- Transcription and captions.
- Jobs and recent outputs.
- Compare engines/voices.
- Engine and model management.

Generated speech immediately appears in the Media Library with playback, exact model/parameters, verification, and **Add to Canvas** or **Add to Video Project** actions.

### Omni chat is unqualified until tested

Current source evidence shows Omni worker chat routes, streaming/cancellation, OpenAI-compatible chat routes, and persisted chat-session APIs. The visible Omni chat has not been user-qualified in this planning conversation, so Rocko must not assume that it works, is wired to the intended models, preserves context correctly, uses tools safely, or represents a full agent.

Before migration, test and classify it:

- Can a session be created, resumed, streamed, canceled, and deleted correctly?
- Which exact worker/model handles each request and what modalities actually reach it?
- Is it plain model conversation, a multimodal inspector, or an agent with tools and authority?
- Are authentication, provider/billing identity, prompts, attachments, memory, and errors visible and correct?
- Does restart/reconnect preserve or corrupt session state?
- Can one session see another session's content, worker state, files, or credentials?
- Does cancellation stop generation and release or retain the expected worker resources?
- Does the UI remain responsive and accurately report unsupported modalities and failures?

The result should be recorded as verified, qualified with limits, blocked, or deferred under the common evidence vocabulary.

### Separate model playground from agent chat

If Omni chat is mainly a way to test a loaded model, preserve that useful function as a clearly labeled **Model Playground** under Models/Engines or Evaluation. It should show the exact endpoint, model, context, modality support, parameters, tokens, latency, and resource use. It is an isolated test session—not another assistant with implied project authority or shared personal memory.

If the chat performs creator planning or tool use, migrate it into Rocko's orchestrator model:

- Main Rocko remains the master conversational relationship.
- **Ask Rocko** inside Create may open main Rocko with a bounded reference to the current media, workflow, project, selection, and visible UI state.
- A complex creator objective may be delegated to a durable **Creator sub-orchestrator** with its own capsule, chat, workers, budgets, memory, and direct user access.
- That sub-orchestrator appears in the Orchestrator Control Center and is visible to main Rocko only at the level the user grants.
- Existing Omni sessions may be imported as provenance-preserving archived conversations or model-playground sessions; they are not silently merged into Rocko's memory.

No hidden Omni agent should independently change models, workflows, files, or projects outside the same authority, job, artifact, and audit contracts used by AR and other orchestrators.

### Context-aware creator assistance

A contextual creator assistant should receive only the state needed for the requested help, for example:

- Current workspace and selected artifact identities.
- Current workflow or project revision.
- User-selected model/engine and visible parameters.
- Validation, placement, job, or render errors.
- Explicitly shared reference media and project constraints.

It should not receive the entire Media Library, unrelated projects, private orchestrator history, secrets, or raw UI state by default. Context packets are typed, reviewable, provenance-bearing, and bounded in size.

### Navigation and usability validation

UI consolidation should be tested with real task journeys rather than judged only from the number of tabs or visual cleanliness:

1. A new user generates and plays first speech without knowing engine names.
2. The user adds a voice/reference and understands whether cloning is supported.
3. The user generates image, speech, music, and video outputs and finds them again.
4. The user moves media to Canvas and VME without understanding backend app ownership.
5. The user discovers and installs an optional engine without cluttering the common path.
6. An expert locates exact model parameters, GPU placement, logs, and manifests quickly.
7. A user asks Rocko for contextual creator help and understands whether main AR or a sub-orchestrator owns the work.
8. Minimal layout, keyboard navigation, screen scaling, restoration, and detached-window behavior remain coherent.

Measure time to first successful output, number of decisions/actions, navigation errors, backtracking, abandoned operations, first-progress latency, and whether users can explain what is currently running and where its result went.

### Convergence principle

> Preserve Omni's hard-won simplicity, import the dedicated TTS Server's depth through one Speech Studio, reveal advanced capability naturally, and let every agentic creator conversation belong visibly to Rocko or an explicit sub-orchestrator—not to a hidden competing assistant.

## 30. Context compaction, native-session ownership, and durable continuity

### Decision

Agent Rocko will not treat compaction as deletion, ordinary chat memory, or a single opaque summary string. Compaction creates a smaller, provenance-bearing **working-context projection** while the canonical event history, workspace evidence, operation state, and reviewed long-term memory remain separate and durable.

TQ's maintained session/workspace/memory-graph architecture is the correct foundation and should be preserved. Pi contributes several strong working-context techniques, but Rocko needs a stricter multi-orchestrator and multi-provider contract than either current implementation alone.

### What TQ currently does

The 2026-08-14 source inspection found three overlapping context-reduction layers:

1. **Bridge working-cache bounds.** `agent/bridge_agent.py::_compact_history_for_memory()` retains a suffix of at most 200 messages and 262,144 serialized characters by default, truncates individual strings at 24,000 characters, omits image bytes from the in-memory history, and removes orphaned tool results. This protects RAM and provider templates, but it can remove old working context without producing a semantic checkpoint.
2. **Automatic agent-loop compaction.** `agent/agent_loop.py::_manage_context()` measures the prompt with the serving engine when possible, includes OpenAI tool schemas, and triggers at 80 percent of the detected context ceiling by default. It keeps the first two and last four messages, asks the currently loaded model for a structured rolling summary, and injects that summary as a synthetic user message. If summarization fails, current source drops the entire middle of the working message list. The emergency path also truncates both `tool` and `user` messages. Those two behaviors are unacceptable as Rocko continuity rules.
3. **Manual `/compact`.** `agent/agent_compact.py` preserves leading system messages and the last four non-system messages, summarizes the middle through the current model, and has a deterministic managed-operation fallback. It is explicitly a separate path from automatic compaction. It uses approximate display token counts, message-count cutoffs, a different prompt, and a synthetic user summary. The normal model-generated path does not verify that the result is actually smaller.

There is also an important good boundary already in production:

- Canonical user/assistant turns are appended to `agent_memory.db` through `session_append()`.
- The compactable model-facing list is persisted separately through `session_context_save()`.
- The maintained conversation graph mirrors canonical turns and bounded receipts while preserving the lossless transcript as the rollback source.
- The mirrored `conversation_history.db` event graph has an FTS5 full-text index with bounded ranked search and filters for session, event kind, role, and time. This is the searchable history/archive surface; the replaceable `session_context` JSON snapshot is not an archive and is not historical authority.
- Managed operations can produce a deterministic compact summary from their durable objective, constraints, decisions, checklist, review state, and pending work.

Therefore, current TQ compaction is functional and has several careful safety fixes, but it is not the final best design. The durable-state separation is strong; the working-context algorithms are duplicated and have correctness gaps.

### Native Codex and Grok sessions

TQ already implements a sound single-history-owner rule for native runtimes:

- Native endpoints default to a fresh session. Persistent mode requires a TQ session identity.
- A new Codex or Grok thread receives TQ's complete bounded working transcript.
- A verified resumed native thread receives only the newest user turn because the native runtime already owns its preceding history.
- Codex resumes by SDK thread ID; Grok resumes with its native session ID.
- TQ resumes only when the incoming message count advanced exactly one user/assistant turn and the previous assistant response hash matches its stored cursor. Compaction, history drift, a changed tool manifest, or a changed immutable runtime scope causes a fresh native thread seeded from TQ's working projection instead of mixing two histories.

This means a persistent CLI or SDK may perform its own internal compaction. Rocko must not attempt to rewrite or second-guess that opaque native thread. Rocko still owns the cross-provider continuity record outside it: canonical observable events, verified operation state, workspace/artifact receipts, the latest Rocko checkpoint, and the native session reference. Hidden chain-of-thought and provider-private KV state are never required for recovery.

Rocko must avoid double compaction. It must never send a full Rocko summary plus old history into an already resumed native thread unless an explicit provider handoff protocol requires it. When Rocko changes the outer projection, provider, permissions, workspace, or tool surface, it should deliberately open a new native thread from the verified projection and record the boundary.

### Ideas adopted from Pi

The Earendil post dated 2026-08-13 and Pi's maintained compaction documentation add several useful techniques:

- Trigger against `effective context - reserved response budget`, not only a fixed percentage.
- Preserve recent work by a token budget rather than a fixed number of messages.
- Prefer compaction after a completed turn. Compact mid-turn only to recover from an actual overflow or an unavoidable huge turn.
- Cut on semantic message/turn boundaries and never separate a tool result from its tool call.
- Handle a single oversized turn explicitly by summarizing its early prefix while retaining its recent suffix.
- On repeated compaction, update the previous summary with only the newly compacted span and carry forward deterministic file-operation data.
- Store compaction as a typed session entry with identity, time, source boundary, tokens before, generation usage, details, and the first retained event.
- Use the same structured summary format for branch handoffs and normal compaction.
- Run summarization as a standalone request with its own summarizer instruction and optional model choice.
- Allow a pre-compaction hook to cancel, add deterministic state, or supply a custom verified summary.
- Keep the plain-text summary portable across providers and models.

Pi's prompt-cache observation is especially important for Rocko's speed goals. Replacing the old prefix with a summary breaks the exact provider prompt-cache prefix; even unchanged recent turns must be computed again after the changed token. New turns can build a cache again. Rocko should therefore compact no more often than necessary, prefer a post-turn boundary, use hysteresis, and expose the latency/cache consequence in telemetry.

### Rocko's stronger compaction contract

Each orchestrator capsule has five distinct state owners:

1. **Canonical event history:** append-only observable user, assistant, tool, artifact, routing, lifecycle, and receipt evidence.
2. **Workspace and operation state:** exact revisions, leases, objectives, task/checklist status, decisions, blockers, reviews, and recovery position.
3. **Reviewed memory:** scoped knowledge with evidence, trust, expiry, contradiction, and invalidation rules.
4. **Working-context projection:** the bounded prompt assembled for one model turn.
5. **Provider-native session:** an optional opaque Codex, Grok, Pi, or other runtime thread with a recorded resume reference and ownership boundary.

Compaction changes only item 4 and may append a typed checkpoint event to item 1. It never silently rewrites items 1 through 3. A provider may independently compact item 5.

The master Rocko orchestrator does not absorb every child transcript. It receives only the latest user-authorized capsule checkpoint, objective, status, blockers, resource state, significant receipts, and links to evidence. Sub-orchestrators exchange the same bounded typed handoff when the user grants visibility; unrelated capsule histories and private memory do not leak through compaction.

### Unified projection algorithm

Manual and automatic compaction must call one engine with different trigger metadata and optional user instructions:

1. Compute the effective provider request ceiling and the real projected input cost, including system/developer instructions, selected memories, tool schemas, images or other modality estimates, and provider framing.
2. Reserve a dynamic output and tool-loop budget based on requested maximum output, model behavior, task phase, and risk. A fixed 16K reserve or fixed 80 percent threshold may be a default, not the invariant.
3. Before lossy summarization, remove replaceable overhead: lazily expose tools, evict stale recall blocks, and replace large retrievable tool/media payloads with durable content-addressed artifact references plus bounded previews.
4. Walk backward by tokens to keep a useful recent window. Preserve complete user turns and atomic assistant-tool-call/tool-result groups whenever possible. Use an explicit split-turn representation for one enormous turn.
5. Combine the previous verified checkpoint with only the new source-event range. Deterministically extract objectives, user constraints, decisions, unresolved tasks, errors, exact identifiers, file/artifact operations, workspace revision, operation status, and provider-session boundaries. Use an LLM primarily for concise narrative synthesis, not as the sole keeper of those facts.
6. Produce a typed checkpoint with schema version, capsule/session/operation/workspace identity, source sequence range and hashes, previous-checkpoint ID, retained-boundary ID, trigger and reason, model/provider/build, token counts, generation usage, summary, structured state, artifact references, confidence, and validation status.
7. Validate required invariants before committing: the output is smaller; required constraints and pending work are present; tool pairs remain valid; referenced evidence is resolvable or explicitly stale; secrets and hidden reasoning are absent; and capsule/workspace scope has not changed.
8. Atomically append the checkpoint event and replace the working projection. The canonical transcript remains unchanged and can reconstruct, inspect, fork, or retry the projection.
9. Recount the final prompt, record cache invalidation and latency telemetry, and fail closed if adequate response headroom was not created.

Generated summaries should use clear structured sections for goal, constraints, verified progress, in-progress work, blockers, decisions with rationale, critical context, failures/recovery attempts, next steps, files/artifacts, and evidence links. Structured fields remain authoritative over prose.

### Failure hierarchy

Rocko must never use TQ's current `head + tail` middle-deletion fallback as silent normal recovery, and it must never truncate an original user message in place.

If compaction fails or remains too large:

1. Keep the previous working projection intact when it is still sendable.
2. Replace retrievable tool outputs and attachments with exact durable references and smaller previews.
3. Reduce or lazily load nonessential tool schemas and recalled memory.
4. Use the managed-operation deterministic checkpoint when available.
5. Retry in bounded chunks or route a standalone summarization request to another qualified endpoint.
6. Start a fresh provider-native session from the last verified Rocko checkpoint when this preserves task authority and state.
7. If none is safe, stop transparently and ask for direction or a larger/different context endpoint. Never claim uninterrupted continuity after unverified deletion.

Large user content, tool results, logs, images, and media belong in the artifact store with hashes, MIME/type metadata, size, retention, access scope, and bounded textual previews. Truncation markers are navigation aids, not substitutes for the original evidence.

### Provider-mode policy

| Mode | History and compaction owner |
| --- | --- |
| Local llama.cpp/vLLM or stateless hosted chat API | Rocko builds and compacts the complete model-facing projection. |
| Persistent native CLI/SDK thread | Native runtime owns its internal history/compaction; Rocko owns the outer canonical history and verified handoff checkpoint. |
| Fresh native CLI/SDK call | Rocko seeds a new thread from one bounded verified projection. |
| One-shot worker/reviewer | Parent sends a bounded assignment capsule; the worker returns typed results and receipts rather than building an unbounded shared chat. |
| Sub-orchestrator | It owns an isolated capsule and compacts independently; Rocko or peers receive only explicitly shared checkpoints/evidence. |

### Speed and prompt-cache policy

- Prefer post-turn compaction, and do not commit a new projection merely because background summarization finished early.
- Use high/low watermarks so the session does not repeatedly compact around one threshold.
- A low-priority summarizer may prepare a provisional checkpoint in parallel when pressure is rising, but it must not steal scarce generation capacity or become authoritative until validated against the current event watermark.
- Use a fresh summarizer routing identity and disable prompt-cache writes for one-off summary requests when the provider supports it.
- Track time-to-first-token before and after compaction, summarization latency, cache read/write changes, tokens saved, frequency, overflow retries, and endpoint contention.
- Permit a dedicated fast summarizer model, but qualify its fidelity. A cheaper model is not automatically safe for high-risk operational state.

### UI and operator control

The ordinary chat UI should show only a small context/headroom indicator. An expandable Context Inspector should expose:

- Which layer currently owns history: Rocko projection or resumed native runtime.
- Effective context ceiling, projected next-turn size, reserved output, and compaction threshold.
- Latest checkpoint time, trigger, source range, retained range, tokens before/after, model, usage, confidence, and validation state.
- Cache-reset indication and measured latency effect.
- Human-readable summary plus structured decisions, constraints, open work, files, artifacts, and evidence links.
- Manual **Compact**, **Compact with focus**, **Start fresh from checkpoint**, **Fork before compaction**, and **Inspect original history** controls.

The user can hide all of this for a minimal interface. Recovery and debugging views can compare the checkpoint against its source range without loading the full transcript into a model.

### Near-term TQ convergence priorities

1. Remove automatic silent middle deletion and stop truncating `user` messages in the emergency tool-result path.
2. Converge bridge bounds, automatic context management, and `/compact` onto one projection/checkpoint engine.
3. Replace fixed four-message tails and first-two-message heads with token-budgeted semantic boundaries and explicit system/developer preservation.
4. Serialize tool calls, arguments, results, attachments, and artifact references intentionally; current summary builders can omit tool-call arguments when assistant content is empty.
5. Persist a typed compaction event immediately and atomically instead of representing the result only as a synthetic `role=user` message.
6. Validate actual post-compaction token size and reduction with the target provider's counting path.
7. Add repeated-compaction, split-turn, summary-failure, provider-switch, native-resume, cache-cost, crash-atomicity, attachment, secret-redaction, and cross-capsule isolation tests.

### Acceptance tests

- A long coding operation survives several compactions without losing an exact user constraint, unresolved blocker, file path, workspace revision, or task status.
- Summary-model failure never silently removes unsummarized user or operational context.
- Tool-call/result groups remain provider-valid at every retained boundary, including one huge tool-heavy turn.
- Canonical history remains complete and searchable after manual, threshold, overflow-recovery, branch, and native-provider compaction.
- Switching between local, hosted, Codex, Grok, and later Pi/Hermes adapters continues from one verified provider-neutral checkpoint without duplicated history.
- Two parallel sub-orchestrators can compact independently without leaking memory, files, provider session IDs, or summaries.
- Restart and recovery rebuild the same logical session from durable evidence even when model processes, KV caches, and native CLI processes are gone.
- Compaction frequency improves usable session length without causing avoidable prompt-cache churn, latency spikes, or model-pool starvation.
- Repeated-summary drift is measured against deterministic facts and evidence; exact/structured state always outranks prose.

### Compaction principle

> Preserve everything as evidence, compact only the model-facing projection, let exactly one layer own each live history, and resume from a verified provider-neutral checkpoint rather than trusting an opaque summary or disposable cache.

## 31. Persistent historical recall across Rocko and sub-orchestrators

### Purpose and separation

Agent Rocko and any sub-orchestrator may remain logically active for days, weeks, months, or longer. Their complete past cannot and should not remain inside a model context, process RAM, native CLI thread, or KV cache. Each orchestrator therefore needs a durable searchable history that it can consult selectively whenever older work becomes relevant.

This is a distinct subsystem from compaction:

- **Compaction** reduces the current model-facing projection so the next request fits.
- **Historical recall** searches durable past evidence and selects relevant events to bring into a future projection.
- **Reviewed memory** contains promoted claims or procedures derived from evidence; it is not a replacement for the evidence archive.
- **Recovery checkpoints** restore current operational position after restart; they do not contain every older discussion or event.

An orchestrator can compact its live context many times while its exact logical history continues growing on disk. It can later retrieve something that no surviving compaction summary contains.

### Per-orchestrator archive

Every Rocko or sub-orchestrator capsule owns a durable append-only event history with:

- Capsule, session, orchestrator, operation, project, workspace, branch, and parent/child identities.
- Monotonic event sequence and exact timestamps.
- User and assistant messages, observable tool/worker/reviewer receipts, decisions, lifecycle events, artifacts, checkpoints, provider boundaries, and failure/recovery events.
- Content hashes, artifact references, model/route metadata, trust/redaction state, and workspace revision where applicable.
- Full-text indexes for exact names, phrases, file paths, errors, identifiers, and decisions.
- Structured indexes for time, event kind, actor, operation, project, workspace, branch, model, endpoint, status, and artifact.
- Optional versioned semantic indexes for differently worded recall. Semantic similarity is supplemental and never replaces exact or structured evidence.

Large tool output, media, captures, logs, and documents remain content-addressed artifacts. The event archive stores bounded searchable text, metadata, hashes, and references instead of duplicating unbounded payloads.

The logical capsule can be unloaded completely. Its model process, endpoint seat, native CLI process, and live context may disappear while the history stays searchable and resumable.

### Recall flow

When an orchestrator suspects that older history matters, it performs a bounded read-only recall:

1. Form a structured query from the current goal, named entities, paths, errors, dates, projects, operations, or user request.
2. Search exact identifiers and structured metadata first, then FTS-ranked text, then optional semantic similarity when wording may differ.
3. Return bounded candidates with date, capsule/session, actor, workspace/branch, event type, excerpt, relevance reason, trust state, and evidence link.
4. Resolve ambiguity rather than blending unrelated hits. The user or orchestrator can narrow by sub-orchestrator, project, time range, file, operation, or branch.
5. Fetch only the exact surrounding event window, checkpoint, receipt, or artifact needed to understand a selected hit.
6. Verify date-sensitive or workspace-sensitive claims against current source and runtime state before treating them as current truth.
7. Insert a small provenance-bearing historical context packet into the next working projection and record a recall receipt describing what was injected and why.

The model should see language such as “historical evidence from sub-orchestrator Video-Research, recorded 2026-05-12” rather than receiving an undated statement that appears current. Old decisions can be superseded, old failures can already be repaired, and an archived file description can be stale relative to the present workspace.

Historical retrieval must not replay months of conversation into a model. It retrieves the smallest coherent evidence window and leaves links back to the complete archive.

### Main Rocko visibility across sub-orchestrators

Main Rocko should have a federated archive-search capability across every sub-orchestrator the user has made visible to it. This provides CEO-level awareness without merging all child histories into Rocko's own context or memory.

Visibility is explicit and independently configurable per capsule:

- **Private:** main Rocko can see only that the capsule exists, or nothing at all, according to user choice.
- **Status only:** Rocko can see objective, state, latest verified checkpoint, blockers, resource ownership, and timestamps.
- **Searchable summaries:** Rocko may search verified summaries and selected receipts but not raw conversation events.
- **Searchable evidence:** Rocko may search and open authorized event excerpts and artifacts.
- **Full delegated oversight:** Rocko may search, inspect, recall, message, pause, resume, or redirect within the user's granted authority.

The user can grant or revoke visibility without copying archives. Revocation stops future discovery and context injection; retention and deletion of already produced receipts follow an explicit policy rather than silent erasure or leakage.

A child does not automatically gain reciprocal access to Rocko or sibling archives. Sibling sharing is a separate grant scoped by project, operation, time, event type, or artifact collection. A shared project can expose its project evidence without exposing personal conversations or unrelated capsule history.

### Federated search architecture

Rocko should maintain a central catalog of capsule/session identity, lineage, visibility, workspace/project scope, latest checkpoint, time range, event counts, and index health. Search can then route concurrently to the eligible archive shards or one shared event store with strict scope predicates.

The physical storage choice may evolve, but the contract is stable:

- Every result is permission-filtered before ranking or display.
- Every result retains its original capsule and evidence identity.
- Cross-capsule search never changes the source archive.
- Reads are bounded, cursor-paginated, cancelable, and safe while the owning sub-orchestrator continues writing.
- A slow, offline, corrupted, or rebuilding archive is reported honestly and does not block searches of healthy archives.
- Indexes are rebuildable from canonical events; they are never the sole copy of history.
- Search, context fetch, artifact fetch, and context injection are separate operations with separate limits and audit receipts.

This enables queries such as:

- “What did we decide about multi-GPU model placement three months ago?”
- “Which sub-orchestrator investigated this same llama.cpp error?”
- “Show the evidence behind the TTS chunking decision.”
- “Find every capsule that modified or discussed this file.”
- “What was Video-Orchestrator doing before the June restart?”
- “Bring the relevant conclusions from that old operation into this new one.”

### Persistent-operation wake and recovery

After an orchestrator has been idle, unloaded, updated, or restarted, it should wake from:

1. Its latest verified operational checkpoint.
2. Current workspace/project and resource state.
3. Outstanding directives, blockers, approvals, and recovery messages.
4. Its recent bounded conversational window.
5. Historical results selected on demand from its archive.

It does not need to reload its complete lifetime transcript. If the recovery prompt or current request references older work, the orchestrator searches the archive and adds only the relevant evidence. Main Rocko can perform the same health and recall checks across visible children after a general AR restart.

### Context hygiene and trust

- Historical evidence is labeled with source, date, scope, and verification state.
- Current source, live runtime inspection, current user direction, and verified operation state outrank old narrative.
- Conflicting historical events remain separate; Rocko must not synthesize them into false agreement.
- Secrets, hidden reasoning, raw provider payloads, and disallowed private capsule content are not made searchable through a broader index.
- Recall results do not become long-term reviewed memory automatically.
- Repeatedly injected archive hits are deduplicated through recall receipts and event identities.
- Context packets expire or are reevaluated when workspace revision, operation, branch, or task changes.

### UI behavior

The normal UI remains simple. A History/Search surface can progressively expose:

- Search this chat, this orchestrator, this project, visible sub-orchestrators, or all authorized Rocko history.
- Filters for date, capsule, project, operation, workspace, branch, actor, event kind, file/artifact, model/provider, and status.
- Ranked excerpts with clear historical dates and source badges.
- Open surrounding events, checkpoint, artifact, lineage, or current capsule status.
- **Bring into current context**, **Ask Rocko about this**, **Fork from here**, and **Resume from verified checkpoint** actions.
- A preview of the exact bounded context packet before manual injection when desired.

Main Rocko's control center can show which child archives are visible, last indexed sequence, index health, active searches, and the most recent cross-capsule recall. Advanced detail can be hidden completely.

### Scale and acceptance obligations

- Months of history do not increase ordinary per-turn prompt size or RAM use.
- A search across many eligible sub-orchestrators fans out concurrently and returns bounded partial results as archives answer.
- Exact path, identifier, error, and phrase lookup stays responsive at multi-million-event and multi-gigabyte scale.
- A result can always be traced to canonical evidence or is labeled unavailable/unverified.
- Compaction cannot make an archived event undiscoverable, and rebuilding an index cannot alter canonical history.
- A private sub-orchestrator never appears in another capsule's search results, embeddings, snippets, suggestions, or context.
- Main Rocko can reconstruct the status and relevant past of every authorized child after restart without restarting or pausing the children.
- Deletion, export, backup, retention, redaction, and content-addressed garbage collection remain scope- and reference-aware.

### Historical-recall principle

> The archive is Rocko's evidence-backed long horizon; compaction is only its short-horizon prompt management. Keep every orchestrator's past durable and separate, then let authorized agents retrieve the smallest relevant piece whenever the present needs it.

## 32. Archive-backed experience replay and learned skills

### Core idea

Rocko's historical archive should do more than restore conversation. It can provide **experience replay**: when a present problem resembles an older one, Rocko or a sub-orchestrator can retrieve the earlier problem, attempts, failures, successful procedure, artifacts, environment, and verification evidence and use that history to solve the current problem faster.

Some repeated, valuable, and sufficiently general problem-solving patterns can then become new learned skills. The archive is the evidence base for skill formation, but an archived success is not automatically a trusted skill.

### Three different products of past experience

1. **Historical solution recall.** Retrieve one older episode as dated evidence for the present task. Nothing permanent is learned merely by recalling it.
2. **Playbook or procedure candidate.** Distill one or more episodes into a scoped, reviewable recipe that Rocko can suggest or test. It is not yet automatically executable as a trusted skill.
3. **Qualified skill.** A versioned capability with explicit triggers, inputs, permissions, procedure, verification, failure handling, provenance, scope, and evaluation evidence. It has passed the configured review and promotion gates.

This separates “we solved something like this once” from “this is a safe reusable capability.”

### Historical problem-solving recall

The archive should derive searchable episode metadata without replacing the original event stream:

- Problem statement and normalized problem signature.
- Exact errors, stack traces, symptoms, paths, APIs, libraries, models, engines, devices, and relevant versions.
- Capsule, project, workspace, branch, source revision, provider, endpoint, and environment identity.
- Attempts made, including approaches that failed and why.
- Commands, tools, edits, artifacts, decisions, approvals, and resource conditions.
- Final outcome, verification evidence, reviewer findings, limitations, and later regressions or supersession.
- Cost, latency, retries, resource use, and quality where measured.

When a similar problem appears, retrieval should return a bounded **solution packet** containing the matching symptoms, the earlier verified result, failed approaches worth avoiding, environment differences, evidence links, and a warning that current state must be checked. Rocko can then adapt the old method instead of rediscovering everything.

An old solution remains historical evidence. Package versions, APIs, hardware, workspace state, permissions, and user intent may have changed. Current inspection and verification always outrank the archived procedure.

### Skill-candidate discovery

Skill candidates can originate from:

- The user explicitly asking Rocko to turn a successful workflow into a skill.
- Repeated successful episodes with the same problem signature and procedure.
- Several orchestrators independently converging on the same method.
- A high-value one-time solution that is expensive, subtle, or likely to recur.
- A newly observed external harness feature that the user asks Rocko to reproduce or improve.
- A recurring failure pattern for which a diagnostic or recovery procedure would prevent wasted work.

Background candidate discovery should be low priority, bounded, and resource-aware. It may cluster authorized episode metadata and propose candidates, but it does not consume scarce model/GPU capacity continuously and does not publish skills without qualification.

Private capsule evidence cannot contribute to a Rocko-wide or sibling skill unless its visibility grant allows that use. A project-scoped procedure remains project-scoped unless deliberately generalized and approved.

### Required skill structure

A learned skill should include:

- Stable identity, version, owner, scope, lifecycle state, and compatibility range.
- Plain-language purpose and precise trigger conditions, including when not to use it.
- Required inputs, prerequisites, dependencies, models, tools, permissions, network access, and resource expectations.
- Parameterized steps rather than hard-coded private paths or one project's identifiers.
- Expected outputs and typed artifact/receipt contracts.
- Verification and acceptance checks.
- Failure detection, recovery, rollback, cancellation, and cleanup behavior.
- Known failed approaches, limitations, unsafe conditions, and escalation rules.
- Source episode IDs, evidence hashes, authors/models, reviewers, evaluation runs, and promotion reason.
- Secrets policy and redaction checks.
- Update, deprecation, supersession, and uninstall behavior.

Provider-neutral skills are preferred when the procedure is portable. Provider-, engine-, operating-system-, hardware-, project-, or model-specific variants should declare that scope honestly rather than hiding assumptions.

### Qualification and promotion pipeline

The default pipeline is:

```text
archived episodes
      |
candidate detection or user request
      |
scoped playbook proposal
      |
provenance, secret, permission, and dependency checks
      |
isolated replay / deterministic tests / evaluation cases
      |
review and risk-appropriate user approval
      |
versioned skill publication
      |
monitored use, feedback, regression checks
      |
retain / revise / supersede / disable / remove
```

Replay must use safe fixtures, snapshots, test workspaces, or read-only simulation unless the user has authorized real effects. Rocko must not repeat an old destructive command merely because it once succeeded.

Qualification should compare the proposed skill against both successful and failed episodes. It should test trigger precision, current dependencies, idempotency where required, cancellation, partial failure, permission enforcement, output validity, speed, and whether a simpler existing skill already covers the case.

Higher-risk skills require stronger review and explicit promotion. A read-only log diagnostic may graduate automatically under an operator policy after deterministic tests; a skill that edits code, changes infrastructure, handles credentials, publishes externally, or controls hardware should not silently become trusted.

### Skill execution and evidence

Every learned-skill run should produce an ordinary operation/skill receipt containing:

- Skill and version.
- Trigger and selected scope.
- Inputs and redacted parameter hashes.
- Permissions and resources granted.
- Steps attempted and observable outcomes.
- Artifacts and workspace revisions.
- Verification result, duration, cost, and failures.
- Source episode or memory references that influenced execution.

These new runs return to the archive as additional evidence. They can confirm the skill, expose a regression, reveal a missing condition, or produce a new version candidate. Rocko should monitor failure and correction rates without allowing a single new run to rewrite the skill automatically.

### Relationship to Rocko self-building

Most learned skills should be modular packages that can be installed, updated, disabled, rolled back, and hot-reloaded without restarting main Rocko or unrelated sub-orchestrators. This is faster and safer than modifying core code for every learned behavior.

When a genuinely new capability requires an adapter, tool, UI surface, provider integration, or core harness change, Rocko can use the same evidence and qualification pipeline to build it into itself. Core self-building then follows the stronger code-change, review, test, staged activation, and recovery-helper contracts already defined for AR. A successful core feature may expose one or more skills, but “learned a method” does not by itself authorize a core rewrite or restart.

Sub-orchestrators may own private or project skills. Main Rocko may catalog them at the user's chosen visibility level, request their use through the owning capsule, or promote a generalized version into a shared capability pack after review. Shared publication never silently mutates the private source skill.

### UI and user control

The History view can offer **Use this solution**, **Bring into context**, and **Propose skill from this work**. A Skills/Learning view should distinguish:

- Recalled historical solutions.
- Candidate playbooks awaiting evidence or review.
- Qualified active skills.
- Project/private/shared scope.
- Evaluation status, compatibility, last successful use, failure rate, provenance, and current version.
- Available updates, superseded versions, disabled skills, and rollback.

The user can tell Rocko to learn a skill, reject a proposal, restrict its scope, require approval on every use, publish it to selected orchestrators, or remove it. Rocko should explain why a candidate was proposed and point to the exact archived episodes behind it.

### Acceptance obligations

- Rocko can retrieve a months-old verified solution and use it as bounded evidence without promoting it to memory or a skill.
- Failed attempts are retained and can prevent repeated wasted work.
- A learned skill always has traceable source episodes and evaluation evidence.
- Project-specific paths, credentials, and private capsule details do not leak into generalized skills.
- Skill promotion cannot bypass current permission, dependency, review, or user-approval policy.
- Skills remain optional, versioned, updatable in place, disableable, and rollbackable.
- A broken learned skill cannot corrupt its own evidence, overwrite its previous trusted version, or restart unrelated orchestrators.
- Cross-orchestrator learning respects visibility grants at discovery, synthesis, evaluation, publication, execution, and later archive search.
- Current verification defeats stale historical confidence when libraries, models, hardware, source, or external APIs change.

### Experience-to-skill principle

> Let the archive help Rocko remember how a problem was solved immediately; let repeated evidence, safe replay, and review decide whether that experience deserves to become a reusable skill.

## 33. Unified four-donor UI, orchestrator workspaces, and bounded client state

### Product-level rule

The final interface is Agent Rocko, not a launcher containing TQ, Omni, TTS,
and VME pages. Donor source remains capability and interaction evidence. The
user navigates by intent: talk, work, create, find media, edit a project, manage
models, understand operations, use the API, or change settings.

Flattening therefore has two simultaneous obligations:

1. Remove historical application boundaries, duplicate settings, private
   ports, duplicate model controls, duplicate logs, and competing
   orchestration surfaces.
2. Preserve the exact specialist capability, scope, parameters, defaults,
   conditional requirements, progress, cancellation, recovery, and artifacts
   that make the donor workflows useful.

A calm default is not a reduced product. It is a progressively disclosed
product whose expert depth remains reachable and testable.

### Stable primary navigation

The recommended primary workspaces are:

| Group | Workspace | Purpose |
| --- | --- | --- |
| Start | Welcome | Conditional first-use guidance; dismissible and restorable |
| Start | Home | Quiet current-state and attention summary |
| Start | Chat | Complete workspace for the selected master/sub-orchestrator |
| Start | Work | Authorized cross-orchestrator portfolio and execution control |
| Create | Create | Speech, image, video, music, audio, and Comfy workflows by outcome |
| Create | Media | Shared artifact library, player, metadata, and lineage |
| Create | Projects | Durable projects, detachable Linux VME, and deliverables |
| System | Models | Library, install, load/place, loaded instances, routes, capacity, engines, playground |
| System | Operations | Observe, evaluate, train, respond, govern, investigate |
| System | API | Unified server state, routes, clients, and independent-use documentation |
| System | Settings | One searchable configuration home with explicit scopes |

Canvas is not a global singleton and every orchestrator is not a top-level
tab. Canvas is a first-class view inside the selected orchestrator's Chat
workspace. The selected orchestrator is an explicit context selector retained
across that workspace's views. Global Work provides the portfolio view.

### Welcome and first successful use

Welcome appears when the user has not dismissed it. The page can hide its own
navigation entry, and Settings > General can show and reopen it. Dismissing the
page is a preference, never an uninstall or loss of documentation.

The mature page should guide a new user through real state rather than a static
tour:

1. Confirm product/build/health and available disk/resources.
2. Explain the lean base and let the user choose optional engines, models,
   CLIs, and creator packs after exact cost/download/build previews.
3. Configure a hosted/native provider or install a local model route.
4. Confirm the selected route without loading a model implicitly.
5. Meet Master Rocko and complete one bounded chat.
6. Optionally create a sub-orchestrator or creator artifact.
7. Show where Stop, recovery, logs, API documentation, and Settings live.

Every checklist state comes from an authoritative capability or operation. A
missing collector is shown as unavailable or unknown, never as a completed or
healthy zero. Until the durable Settings service is connected, the early shell
may store only the Welcome visibility preference locally and must say so.

### Selected-orchestrator workspace

TQ's frontend has one global Chat object, one active transcript, one active
profile/session/managed operation, and one Canvas boundary. Switching profiles
clears that visible state. AR must not carry that singleton architecture.

The browser client uses an `OrchestratorWorkspaceRegistry` concept keyed by:

```text
capsule_id
session_id
optional operation_id
```

Each durable master or sub-orchestrator exposes these contextual views:

- **Chat:** retained conversation, streaming, attachments, typed results,
  approvals, and route controls.
- **Canvas:** that capsule's visual working arrangement, stable artifact
  references, previews, revisions, source, and details.
- **Process:** steps, operations, route/reasoning allocation, timing, budgets,
  blockers, progress, pause/resume/steer/cancel, and next action.
- **Team:** delegated orchestrators, workers, reviewers, verifiers, mailboxes,
  assignments, and ownership.
- **Context:** active context, history, recall, memory provenance, visibility,
  checkpoints, fork/resume, and workspace/branch identity.
- **Artifacts:** exact inputs/outputs, revisions, lineage, project/media links,
  and open-in-workspace actions.
- **Evidence:** receipts, claims, verification, independent review, failures,
  trace, and correlated logs.
- **Manage:** resources, tools, methods, sharing, permissions, recovery,
  lifecycle, archive, clone, and export.

Master Rocko has its own capsule workspace plus the authorized CEO portfolio in
Work. A sub-orchestrator has the same durable shape but only its granted
visibility and authority. Transient workers, reviewers, and verifiers normally
remain entries under the owning orchestrator's Team/Process views; they become
directly selectable only if promoted to a durable user-facing capsule.

A profile is reusable configuration. It is not a conversation, Canvas, or
orchestrator identity, and changing a profile must not clear another capsule's
workspace.

### Durable Canvas requirement

The UI route alone is insufficient. AR requires a named durable Canvas
document authority because current source has durable capsule sessions,
mailboxes, chat, owned operations, workspaces, artifacts, and history but no
dedicated per-capsule Canvas service.

A Canvas document should contain only bounded presentation and reference data:

- canvas ID, owner capsule, optional session/operation/project scope;
- schema version, revision, change token, timestamps, and lifecycle;
- nodes with stable artifact/document/URL references and bounded annotations;
- edges/groups/layout/viewport and selected revision references;
- provenance and permission labels.

It must not duplicate artifact bytes, media, full conversations, logs, model
state, or project documents. Commands use optimistic revision checks; views
can obtain a bounded snapshot plus ordered catch-up. A capsule may have one
default Canvas and additional named/operation/project Canvases without losing
the ownership boundary.

### Global Work

Work provides cross-capsule visibility without merging capsule state:

- active/waiting/blocked/paused/completed operations;
- orchestrator ownership tree and authorized direct entry;
- workers, verification, review, evidence, retry, and cleanup;
- schedules, next dispatch, history, and recovery;
- Inbox for approvals, policy gates, conflicts, incidents, and blocked user
  decisions;
- permission-scoped cross-orchestrator history and resume/fork actions.

Every row links to the exact owning capsule and operation. Work is a projection
and command surface over existing authorities, never another scheduler.

### Models and direct inference

Models owns all model-facing administration:

- **Library:** definitions, revisions, formats, capabilities, license/privacy,
  size, installed state, and Hub discovery.
- **Install:** optional components/models/engines, shared dependencies/blobs,
  disk/build/download impact, update/repair/remove, cancellation, and rollback.
- **Load & Place:** device, memory, precision, context, replicas/sharding,
  control-plane reserve, and exact preflight.
- **Loaded:** instances, warm state, resource ownership, load/unload/reload,
  endpoints, and cleanup.
- **Routes:** logical aliases, eligible endpoints/placements, limits, cost,
  fallback, policy, and routing explanation.
- **Capacity:** GPU/RAM/context/queue/provider quota and what-if planning.
- **Engines:** llama.cpp families, vLLM, hosted, native CLI, TTS, Omni, Comfy,
  and future optional runtime readiness/version/evidence.
- **Playground:** clearly labeled direct model inference with no implicit agent
  identity, durable memory, or hidden orchestration.

TQ's Model Hub and complete llama.cpp/vLLM/remote/LM Studio parameter coverage
are strong donors, but engine instance tabs do not become global navigation.
Credentials and provider sessions live in Settings; actual downloads,
installs, loads, placement, and removal live in Models.

### Creator convergence

Create begins with the desired output rather than the donor or engine:

- Studio;
- Speech;
- Image & Video;
- Music & Audio;
- advanced Comfy Workflows.

Each creator workspace follows the same disclosure ladder:

1. essential input, output, and quality/speed intent;
2. recent/recommended engine, model, voice, or workflow;
3. references, style, timing, destination, and output options;
4. exact selected-engine parameters and dry-run/preflight;
5. placement, dependency, manifest, log, diagnostic, and raw request detail.

Speech unifies TTS Server and Omni speech engines while preserving every
engine's distinct reference, language, style dialect, voice, post-processing,
verification, long-form, dialogue, chunk, caption, and output behavior. Image,
video, music, and audio similarly share the AR job/artifact/resource plane but
do not erase engine-specific controls.

Omni chat surfaces do not become independent hidden agents. If a surface is
only direct multimodal model testing, it moves to Model Playground. If it
offers agentic creator assistance, it becomes an explicit creator
sub-orchestrator using the common selected-orchestrator workspace. "Ask Rocko"
passes a bounded current selection/workflow/project context packet; it does not
copy all creator state or create another chat authority.

### Media and projects

Media is the one artifact-facing library for generated, imported, transformed,
edited, rendered, and delivered content. It provides virtualized grid/list
views, search/filter/collections, playback, waveform/captions, technical and
generation metadata, provenance, and lineage.

TTS voice references, generated chunks/finals/edits/captions, Omni outputs,
Comfy outputs, VME media-bin entries, and final renders retain their specialist
metadata while resolving through stable AR artifact identities. Volatile
browser-only response histories are not competing authorities.

Projects owns durable project discovery, revisions, specialist editor entry,
and deliverables. The Linux VME owns video timeline/project semantics but uses
AR project, artifact, job, resource, and shutdown authorities.

### Detachable VME and reusable detached views

Embedded and detached VME are two views of the same canonical versioned
project/job document:

- both open the same project ID and revision stream;
- commands include an expected revision/change token;
- the server is the sole mutation authority;
- each view receives bounded snapshot plus ordered catch-up;
- optional browser-to-browser hints never become authoritative;
- local view state is small, disposable, and separate from the project;
- opening another view never starts another render or generation job;
- closing a view only releases that view and never cancels work;
- multi-monitor layout restoration is bounded and versioned.

The pattern should later support detached logs, training monitors, media
previews, comparisons, and selected-orchestrator chat.

### Unified Settings

Settings uses a searchable internal tree under a small number of secondary
areas:

- **General:** Welcome/startup, navigation, language, notifications, ordinary
  defaults.
- **Appearance:** theme, density, motion, accessibility, visualization palette,
  and layout preferences.
- **Intelligence:** agents/orchestration profiles and defaults; models/compute
  defaults; providers/accounts/native CLI sessions; memory/context;
  permissions, quality, safety, kill switches, and approvals.
- **Creation:** durable Speech, transcription, image, video, music, audio,
  media, and Video Editor defaults.
- **System:** components/updates, storage/retention, API/remote access,
  diagnostics, recovery, backup, guardian, and shutdown policy.
- **Advanced:** compatibility behavior, runtime limits, developer terminal,
  contracts, raw diagnostics, and export.

Every setting displays its scope and provenance: app, user, project,
orchestrator capsule, engine/profile, or session. Values with different scopes
are not silently merged. Per-generation and per-operation parameters remain in
their workspaces. Install/load/remove and cleanup actions remain in their
operational workspaces; Settings stores policy/defaults and links to actions.

AR's catalog already declares `settings.read` and `settings.manage`, but those
capabilities are not yet production-bound. Durable unified settings require a
revisioned authority before donor settings can be called migrated. Local theme,
density, motion, and initial Welcome visibility are explicitly temporary
device preferences, not proof of that service.

### Operations and the shadow dashboards

The six shadow-dashboard projects are UX/data specifications, not live donor
features. Recompose them under one Operations Center:

- **Overview / Inbox:** health, attention, active operations, approvals.
- **Observe:** Model Meter, routing/capacity, Context & Memory, collectors.
- **Evaluate:** fixed suites, comparisons, regressions, promotion readiness.
- **Training:** optional datasets, recipes, runs, checkpoints, evaluation,
  export, and lineage.
- **Respond:** incidents, alerts, systems/providers, timeline, rehearsed and
  authorized recovery.
- **Govern:** tools, approvals, changes, drift, data, retention, audit.
- **Investigate:** global trace search, logs, replay, evidence, sources,
  adapter health, diagnostics, and maintenance.

Read-only observation precedes control. Every value carries observed,
estimated, stale, partial, simulated, fixture, or unavailable state. Controls
require exact target, impact preview, authority, confirmation where warranted,
receipt, and rollback/recovery semantics.

### First-party UI application-service session

The browser UI must consume the same application-service contracts as direct
and remote clients without embedding a reusable remote bearer secret in page
source or inventing legacy endpoints per screen. Current source now exposes an
explicit same-origin UI session boundary with short-lived, least-privileged
authority, loopback/Host/Origin/Fetch Metadata enforcement, CSRF on every
application-service call, bounded request identity/deadlines/rate/body bytes/
concurrency/replay history, and revocation plus cancellation on Stop or server
close. Remote bearer/TLS behavior remains independent.

The `HttpOnly`, host-only, `SameSite=Strict` cookie never enters JavaScript.
The separate CSRF value lives only in the browser application-client module;
neither credential is placed in page metadata, DOM state, storage, logs, or a
query string. The old AR page-token shutdown route is retired. The
`/api/ui/v1` prefix translates to canonical application-service paths and
invokes the same registry, schemas, results, events, and shutdown authority; it
is not a second business API. Initial production scope is deliberately limited
to capability/system read and shutdown. Media/artifact scope is added only with
the qualified Media mount. ADR 0050 is the applied contract.

The remaining loopback legacy mutations are compatibility surfaces, guarded by
exact loopback/Host/Fetch posture, exact Origin when present, duplicate-header
and Transfer-Encoding rejection, plus a nonsecret explicit unsafe-request
marker. This is anti-CSRF posture, not authentication; migrate the callers to
typed v1 services and retire the routes. Native artifact verification and
range reads are cancellable and deadline-bound, but current delivery still
rehashes the complete blob for every request. Media activation therefore
requires a safe bounded integrity-reuse design or an equally explicit
alternative; it must not add an unbounded or stale verification cache.

### Pre-donor UI authority sequence

The first-party client closes transport/session invocation only. It does not
make the transitional repository `/api/state` slice or ten-second product poll
the final browser state architecture. Before any specialist donor controller
mounts, proceed in this dependency order:

1. Inventory all product-state and asynchronous-job projection sources with
   their real owners, identities, schemas, freshness, revision/cursor,
   lifecycle, bounds, and read scopes. This is not an inventory of model/LLM
   providers.
2. Compose a read-only `ProductStateProjectionAuthority` and common job
   projection over those owners. Provide one generation-aware bounded cursor/
   event plane and one explicit least-privilege aggregate-read capability.
   Never dynamically grant all source scopes. This projection does not become
   a scheduler or domain mutation owner; SSE is delivery and the durable cursor
   is reconnect authority.
3. Layer one browser `ProductStateClient` on
   `FirstPartyApplicationClient`. The former owns selector/cache/stream/resync
   and disposal behavior; the latter continues to own session transport and
   typed invocation. Do not combine their responsibilities.
4. Implement durable revisioned scoped Settings, then migrate the explicitly
   local Welcome and appearance preferences with provenance.
5. Implement durable revisioned per-capsule Canvas reference/presentation
   documents, followed by the bounded keyed workspace lifecycle.
6. Only then mount one exact specialist donor vertical slice through the
   transfer ledger.

The aggregate projection is distinct from the legacy `_ProjectionStore`,
ADR 0002's pure generation-aware connection contract, and
`ProductOperationProjectionDirectory`. Those remain inputs or narrower
contracts, not evidence that the whole product plane already exists.

### Exact control migration ledger

Every source UI area is assigned one disposition:

- Preserve;
- Improve;
- Unify;
- Optional pack;
- Compatibility;
- Retire.

Every actual control then has one migration record:

```text
donor and source path
source selector/control identity
source label and control type
workflow and scope
wire field name and type
default authority
units/range/options
visible-when and required-when rules
source endpoint/request/response fields
AR capability and destination view
artifact input/output role
progress/error/cancel/recovery contract
disposition and transfer state
tests and qualification evidence
```

DOM IDs are not wire contracts. UI code constructs a typed view model, validates
the outgoing request against the exact capability schema, sends it through the
one application-service client, validates the response, and can round-trip the
request back into the form. Unsupported, renamed, missing, stale, or silently
dropped fields fail the transfer gate.

Schema-driven forms are appropriate where the backend schema is authoritative
and enriched with labels, units, ordering, help, conditional requirements, and
safe recommended ranges. Explicit adapters remain appropriate for complex
workflows. A raw JSON escape hatch never substitutes for a usable expert UI.

### Shared job and progress language

Every asynchronous action uses the common operation/job identity and a finite
state vocabulary such as:

```text
planning -> awaiting_confirmation -> queued -> starting -> running
         -> cancel_requested -> cancelled
         -> completed
         -> failed / timed_out / indeterminate / stale
```

Only states supported by the exact operation are shown. A spinner without a
job ID, current phase, activity/freshness, cancel behavior, or terminal failure
path is forbidden. Unknown percentage remains an honest indeterminate progress
display with current activity and elapsed/timeout data; the UI never fabricates
a percentage.

### Performance, resource, and memory architecture

The four donor controllers must not run side by side. AR uses one browser-side
product state layer over the generation-aware snapshot/event contract:

- one canonical global snapshot per window;
- one detailed product event stream per window, with one bounded fallback poll
  scheduler only when streaming is unavailable;
- selector-based subscriptions so unrelated views do not rerender;
- ordered cursor catch-up, stale-state removal, and deterministic resync;
- coalescing for high-rate telemetry and animation-frame-bound visual updates;
- route/view lifetimes that own and dispose listeners, timers, fetch abort
  controllers, streams, observers, media elements, decoders, and object URLs;
- hidden views stop detailed subscriptions and expensive painting;
- detached views share server state rather than copied mutable datasets.

Large histories, models, media, jobs, logs, traces, projects, voices, and
artifacts are cursor-paginated and virtualized. Canvas and VME timelines render
only visible nodes/tracks/clips plus bounded overscan. Waveform peaks and
thumbnails are bounded derivatives rather than complete media held in browser
memory.

The workspace registry retains lightweight durable handles for many capsules
but only a small bounded LRU of hot rendered workspaces. Full transcripts,
artifacts, media bytes, logs, and operation histories remain server-owned and
are fetched in bounded windows. Cache keys include identity and revision;
eviction disposes resources but never deletes durable work.

Media/object URLs use explicit ownership or reference counting and are revoked
on replacement, Stop, completion, and view disposal. In-memory base64 response
histories are compatibility-only for small previews, not the normal artifact
path. No unbounded arrays, queues, undo stacks, event buffers, thumbnail caches,
or retry loops are allowed.

Concurrency is introduced only where measurement and independent ownership
justify it. Avoid expensive deep cloning, full-document serialization on
pointer movement, repeated derived-data scans, duplicate media decoding, and
multiple views launching the same backend job. Performance work must preserve
revision, authority, cancellation, evidence, and cleanup correctness.

### UI transfer acceptance obligations

- A user can reach every preserved donor capability without learning donor
  names or ports.
- Ordinary startup and first successful use remain understandable without
  displaying every parameter.
- Every master/sub-orchestrator retains independent chat, Canvas, process,
  context, team, artifacts, and evidence through switching and restart.
- Every transferred parameter has an exact wire mapping and round-trip test.
- Engine-specific required fields, dialects, licenses, privacy warnings, and
  ranges are not lost behind generic controls.
- Every expensive action has preflight, visible durable state, cancellation
  where supported, failure detail, retry/recovery, and cleanup.
- Settings always reveal scope/provenance and cannot overwrite a different
  scope accidentally.
- Detached VME uses the same project/revision/jobs and closing it does not
  cancel work.
- No source dashboard is labeled live while using fixtures or missing
  collectors.
- Remote and direct callers retain the full API independently of the GUI.
- Hidden views, long sessions, repeated switching, large libraries, and
  multi-window editing do not cause polling multiplication, unbounded memory,
  duplicate jobs, or leaked processes/browser resources.
- Accessibility, keyboard operation, reduced motion, high contrast, and
  recoverable focus are preserved through progressive disclosure.

### Unified-UI principle

> Preserve the power, erase the historical seams, and make every piece of state have one owner. The interface stays calm because it reveals the right depth at the right time, not because capability was discarded.
