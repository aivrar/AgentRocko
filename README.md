> **Directory navigation:** [Current work, archived reports and storage locations](DIRECTORY-GUIDE.md).

# Agent Rocko unified Linux distro foundation

Documentation: [organized index](docs/README.md) and [workspace navigation](docs/WORKSPACE-NAVIGATION.md).

> Harness planning/status: [master overview](HARNESS-MASTER-OVERVIEW.md),
> [current directives](CURRENT-USER-DIRECTIVES.md), [live readiness scorecard](docs/reports/history/2026-09-06/2026-09-06-OVERALL-READINESS-SCORECARD.md).
> Historical checkpoints and percentages below describe their recorded scopes;
> they are not current complete-port or competitive-superiority claims.

Agent Rocko is the active product. It is being built as one Linux distro with
service identity `agent_rocko`, one Agent Rocko-owned Python installed into
directly by default, and one stable public ingress at `127.0.0.1:10190`.
`CURRENT-USER-DIRECTIVES.md` and ADR 0010 govern this endpoint. The inventories
below are donor/migration evidence; they do not define the installed topology.
The separate VME Windows build is out of scope and must not be used as the VME
donor.

## Current portable baseline

The latest fully qualified portable generation is retained at
`build/portable/AgentRocko-0.1.0-20260829-145430`. Its rootfs is
1,249,505,280 bytes with SHA-256
`90452810A9BF70308518F605F91445D90986F46AD7783973EEEE44D2E7092772`.
It contains the completed headless pre-UI foundation, production
self-awareness, guarded self-build, CEO/master/sub-orchestrator composition,
the unified mediated application-service harness, creative convergence,
shared-CAS optional packs and artifacts, the AR-owned VME render compiler, and
the reviewed-candidate promotion handoff. It has one direct PGO/LTO CPython
3.14.7, no venv or build toolchain, one public 10190 ingress, and a lean
first-run default. Relocated and fresh two-start lifecycle qualification pass;
see `docs/reports/ui/2026-08-29-AR-PRE-UI-FOUNDATION-COMPLETION-REPORT.md` and the matching
`2026-08-29-pre-ui-*` qualification records.

The runnable portable-app envelope is rooted directly at `E:\AgentRocko`.
`AgentRocko.exe` is the stable native Windows guardian;
`AgentRockoRuntime.exe` is the replaceable portable host. The remaining exact
replaceable envelope is `app.json`, `webview.dll`,
`artifact-manifest.json`, `linux/rootfs.setup_hash`, and
`linux/rootfs.tar.gz`; `guardian-state/active.guard` holds the stable active
identity. The visible root envelope now exactly matches generation
`20260829-145430`. It was atomically promoted after both portable
qualifications, with the stable guardian switched last. One exact visible
rollback remains and the prior qualified generation `20260829-123904` is
retained.

The exported file was independently rehashed and imported into a relocated
temporary WSL instance. Qualification proved installed direct CPython 3.14.7,
no venv/user site, required native modules/product data, first-start H2
configuration, exact optional-component review planning, build-toolchain
removal, a passing product doctor, 40 native capabilities/OpenAPI paths, 89
public schemas, authenticated artifact/SSE behavior, two real starts, and zero
checked listener/process survivors. The installed image also exposes the new
VME production schema and symbolic Comfy compiler. Promotion evidence is
indexed by `docs/reports/ui/2026-08-29-AR-PRE-UI-FOUNDATION-COMPLETION-REPORT.md`.

No production `linbox-Agent_Rocko` distro is left registered in the development
machine; the portable host is expected to import that identity from the rootfs
on first use. This is the lean qualified backend platform, not a statement that
all TTS, Omni/ComfyUI, VME timeline/render/editor, inference-engine, or unified
UI work is finished. Those heavy surfaces remain optional and are installed
only through qualified AR-owned lifecycle paths.

The former top-level `.venv` was an unused Windows development environment and
has been retired under ignored recovery state. It is not the AR runtime. The
portable distro has one direct CPython 3.14.7 and no venv.

Current source is newer than the visible portable because the unified UI shell,
first-party browser session, and application client were intentionally not
rebuilt into a 1.24 GB image during early UI-foundation iteration. The
qualified portable headless product includes the application-service
catalog, authenticated `/api/v1` ingress, normalized state/artifacts, durable
private workers and shutdown, creator services, observability/resources,
optional component planning, generated API/client, ranged artifact delivery,
current VME production/timeline semantics, the durable `rocko` master/sub-
orchestrator fabric, implementation/history self-knowledge, guarded candidate
self-build, and exact approval for mediated effects. Current source additionally
implements the AR-owned shell and first-party application-service session,
durable Settings and per-capsule Canvas, bounded keyed browser workspaces, a
real selected-orchestrator Conversation, and truthful read-only Work Active and
Orchestrators views. ADR 0055's real Playwright replay passes long streaming,
explicit Stop, restart hydration, desktop/mobile rendering, and two clean
whole-product shutdowns. Remaining optional engine breadth, GPU/model/
perceptual and neutral benchmark evidence, Operations core, Models, creator
controls, and broader donor UI parity remain explicit later gates.

## Current UI source checkpoint

The latest source checkpoint is ADR 0055 and
`docs/reports/harness/2026-08-30-AR-CONVERSATION-AND-WORK-BASELINE-COMPLETION-REPORT.md`. It adds
the selected master/sub-orchestrator Conversation and the read-only Work Active
and Orchestrators mounts without copying a donor controller, opening a second
port, or introducing another state owner. The combined backend gate is 180
passed with one expected Windows symlink skip; all UI Node tests pass 67/67.
The real served-browser evidence and desktop/mobile screenshots are the three
files under `docs/qualification/` whose names begin
`2026-08-30-conversation-and-read-only-work`.

The TQ chat/workspace ledger has seven exact and seven qualified mappings, but
the 74-control source surface remains deliberately `mount_ready: false`. The
next visual slice is Operations core; Models and creator surfaces follow it.
Current UI source is still newer than the retained portable generation.

## Completeness contract

These reports plus the `appendices/` catalogs are migration inventories for
the historical donor surfaces: HTTP routes, CLI verbs, model/engine
IDs, pins, ports, skills, profiles, orchestrator tools, and test names.

A new agent should **not** invent endpoints or pins. If a field-level
schema is needed, open the machine file named in the appendix (typed
routers, `http_routes.v1.json`, `API_REFERENCE.md`, `env_vars.md`).
Function bodies of the 1358 TQ modules are not transcribed; every
module, profile, skill, and test **name** is.

| Appendix | Contents |
| --- | --- |
| [appendices/TTS-COMPLETE.md](appendices/TTS-COMPLETE.md) | Every TTS HTTP route + pipeline fields, 19 infer adapters, 72 CLI verbs, tests |
| [appendices/OMNI-COMPLETE.md](appendices/OMNI-COMPLETE.md) | All 208/211 Omni routes, Comfy proxy allowlist, **every typed request model**, tests |
| [appendices/VME-COMPLETE.md](appendices/VME-COMPLETE.md) | All 159 VME routes, 46 orchestrator tools, 51 recipes, **clip/track `$defs`** |
| [appendices/TQ-COMPLETE.md](appendices/TQ-COMPLETE.md) | 109 agent modules, 59 profiles, 50 skills, `tq_coding` map, test map |
| [appendices/TQ-HTTP-COMPLETE.md](appendices/TQ-HTTP-COMPLETE.md) | **Every** TQ `register(ctx)` HTTP path (agent/fleet/llama/vLLM/hub/remote/connectors/system) |
| [appendices/TQ-PROFILE-FLOORS.md](appendices/TQ-PROFILE-FLOORS.md) | All 59 profile `tool_filter_floor` + allow/deny lists |
| [appendices/TQ-TESTS.md](appendices/TQ-TESTS.md) | All 569 `tests/test_*.py` + 105 `tests/live_*.py` names |
| [appendices/LIVE-VHDX.md](appendices/LIVE-VHDX.md) | Live WSL interiors: TQ `/opt/models`, Omni persist, TTS data, torch/vLLM |

---

These reports index the four donor products whose reviewed capabilities are
being rebuilt as one application. They are inventories, not the installed
topology. Current source, tests, ADRs, the transfer ledger, and the fresh-distro
directives decide AR paths, ports, runtimes, and current dependency versions.

| Report | App | Distro / runtime | Preferred ports |
| --- | --- | --- | --- |
| [01-TQ_Server.md](01-TQ_Server.md) | TQ Server | `linbox-TQ_Server` (WSL) | UI/API `10090`; llama/vLLM fleet `8080–8119`; remote-API virtual `9100–9199` |
| [02-tts_server.md](02-tts_server.md) | TTS Server | `linbox-TTS_Server` (WSL, hard-bound to `E:\tts_server`) | Gateway `8300`; WebView bridge `9300` |
| [03-video-maker-editor.md](03-video-maker-editor.md) | Video Maker Editor | Capability source `E:\video-maker-editor`; separate Windows packaging excluded | Historical bridge `8764` is not used by AR |
| [04-Omni_Studio.md](04-Omni_Studio.md) | Omni Studio | `linbox-Omni_Studio` (WSL) | Bridge/UI `9200`; gateway `8200`; ComfyUI `8188–8199`; workers `8201–8250` |
| [05-SHARED-DEPENDENCIES-AND-MERGE.md](05-SHARED-DEPENDENCIES-AND-MERGE.md) | Cross-app | — | Port map, torch/HF/model sharing, merge constraints |

The Linbox child-template host skeleton at `E:\linux\template` supplies the
portable host pattern only. AR builds and owns a fresh rootfs; it does not copy
a donor distro or donor Python environment.

## Source file counts (approx., excluding node_modules / isolated labs / VME audit dumps / vendored music-py)

| App | `.py` | `.md` |
| --- | ---: | ---: |
| TQ Server | 1358 | 383 |
| Video Maker Editor | 366 | 90 |
| Omni Studio | 126 | 38 |
| TTS Server | 20 | 8 |

TTS is small on purpose: almost all product logic is `server/*.py` plus a
large `install_model.sh`. TQ is the giant (agent + coding + eval + tests).

## One-screen truth

Historically, the four apps already knew they were a suite. TQ was the
coordinator. Omni
owns image/video/music GPU generation. TTS owns speech engines. Video
Maker owns timeline and FFmpeg render. They already
call each other over loopback HTTP plus an AppHub discovery registry.

Those historical products do **not** share Python environments, Hugging Face
caches, or model directories. That observation is migration evidence, not the
Agent Rocko endpoint. AR begins from one canonical distro Python and shares
compatible dependencies; a narrow compatibility environment is permitted only
after an incompatibility is proven.

## Apparent on-disk runtime blobs (Windows file size)

These are the packaged Linux disks / fallbacks. WSL `ext4.vhdx` files are
often sparse; the numbers below are the Windows `Length` field, not
proved allocated bytes.

| App | `wsl\ext4.vhdx` | Fallback / base |
| --- | ---: | --- |
| TQ Server | 576,819,560,448 (~537 GiB) | `linux\ubuntu-base.tar.gz` 28.6 MiB |
| TTS Server | 441,657,065,472 (~411 GiB) | `linux\rootfs.tar.gz` ~10.1 GiB + ubuntu-base 28.6 MiB |
| Video Maker | 1,134,559,232 (~1.06 GiB, leftover) | `linux\rootfs.tar.gz` ~931 MiB; not used by native launcher |
| Omni Studio | 942,468,497,408 (~878 GiB) | `linux\ubuntu-base.tar.gz` 28.6 MiB |

## Donor-migration safety notes

- Do not install one global `torch` / `transformers` and hope every engine
  imports it. Pins conflict (TQ `torch==2.11.0`, Omni `torch>=2.6,<2.8`,
  several TTS engines `torch==2.8.0`, Voxtral pulls its own vLLM/torch).
- Do not point unchanged donor installations at one of their historical venvs
  and call that the AR runtime. Port and qualify their code against the
  Agent Rocko-owned Python and dependency baseline.
- Do not delete any `wsl\ext4.vhdx`. Those disks are live model/runtime
  state, not caches.
- Do not move TTS off `E:\tts_server` / `linbox-TTS_Server` without
  rewriting its fail-closed path contract.
- Do not inspect or migrate from the separate VME Windows build. The
  VME capability source is `E:\video-maker-editor`; transfer it one reviewed
  Linux-compatible capability at a time into AR-owned code.

## Product manifest validation

Validate the installed Agent Rocko product manifest with either entry point:

```text
python -m agent_rocko product validate
agent-rocko product validate
```

Both commands validate `config/product/agent-rocko.json` and return a
nonzero exit code with a concise diagnostic when it is missing or invalid.
The old F0 donor registry is retained under `config/migration/` as historical
evidence and is not packaged as installed configuration.

## One Agent Rocko operation and ingress path

The public operation CLI writes the same bounded, atomic repository vertical
slice checkpoint that the served UI and status command reconstruct:

```text
agent-rocko operation run --checkpoint state/repository.json --allow-synthetic-demo
agent-rocko operation status --checkpoint state/repository.json
agent-rocko serve --checkpoint state/repository.json
```

The synthetic switch is for explicit foundation demonstrations only. Real
harness execution must supply the inspection artifact, worker-result artifact,
verification observation, and independent review inputs.

`agent-rocko serve` binds `127.0.0.1:10190` by default. Its authenticated
`/api/v1` application-service ingress now includes typed TTS, ComfyUI, Omni
catalog/placement, shared media finishing/VME rendering, and VME project and
timeline commands in addition to product health, operations, artifacts, and
shutdown. Loopback compatibility routes remain for earlier slices. Non-
loopback use requires scoped credentials plus direct TLS or an authenticated
trusted proxy; no donor public listener is exposed.

The first backend-only unified model harness is also implemented in current
source. It gives ordinary chat and an explicitly started, read-only durable
repository-analysis operation one canonical SQLite event authority, one bounded
context projector, one provider-neutral OpenAI-compatible transport, immutable
artifacts, exact verification/review binding, restart refusal for ambiguous
model calls, streaming, pause/steer/cancel, and shutdown-wide cancellation. Its
HTTP and SSE routes remain under the same 10190 ingress at `/api/harness/*`; no
new user-facing port or UI was added.

Current source also contains the backend-only H3 durable recursive harness:
one event-backed capsule graph, one immutable operation DAG over the H2 broker,
exact owner-cancellation delivery, verified context checkpoint/handoff/restore,
incremental implementation/capability awareness, permission-filtered historical
recall, and a transport-neutral bounded JSON SDK. Its integrated CPU-only
qualification survives child passivation and fresh authority reconstruction,
then wakes, steers, reattaches, completes every acceptance gate, and closes
without an active resource lease or process binding. ADR 0027 adds bounded
concurrent ready-frontier supervision and crash-safe schedule dispatch over
those same H2/H3 authorities. It adds no UI or listener. Qualified portable
generation `AgentRocko-0.1.0-20260828-153013` contains the earlier H3
foundation but predates ADR 0027; the latest supervisor/schedule runtime is
qualified in source and an isolated wheel, not yet in that rootfs.

The harness is opt-in until worker and independent reviewer routes are
qualified. Set `AR_ENABLE_MODEL_HARNESS=true`, configure distinct
`AR_HARNESS_WORKER_ENDPOINT`/`MODEL` and
`AR_HARNESS_REVIEWER_ENDPOINT`/`MODEL` values, and set
`AR_HARNESS_REPOSITORY_ROOT`. Optional `*_API_KEY_ENV` settings name the
environment variable holding a credential; credentials are not CLI values or
durable state. Local routes default to `local_only`; remote routes require
explicit `remote_allowed` privacy and HTTPS. This adds no provider SDK,
inference engine, model install, venv, or second Python. See ADR 0016.
The reproducible behavior corpus and real-route performance/resource evidence
gate are in
[`docs/foundation/model-harness-golden-behaviors.md`](docs/foundation/model-harness-golden-behaviors.md).

## Unified harness application tools

Ordinary `rocko` and sub-orchestrator chat can use the same frozen
application-service registry exposed to authenticated remote clients. AR calls
those services directly in process; it does not loop through HTTP or add a
second API, scheduler, lifecycle owner, Python, environment, or port. The
master sees every request-ready capability. A child sees only its exact
assigned capability IDs.

Read-only capabilities can complete in the same model turn. Every other
capability pauses before its handler executes and requires approval bound to
the exact invocation hash. Remote callers inspect and approve through the
existing `/api/v1/orchestrators/chat` service, then resend the identical
request identity to resume without repeating the first provider turn.
Recursive application-service workers are observational-only; hidden effect
approval is not inferred from task text.

The live self-model now reports the exact 1.7.0 routing policy (11 roles, 12
skills, 11 phases), provider identities, mediated-tool split, and complete
TQ/harness, TTS, Omni, ComfyUI, VME, and shared-foundation capability views.
Those are projections of one registry, not six embedded application bridges.
See [ADR 0041](docs/decisions/0041-unified-mediated-application-service-tools.md)
and
[the implementation guide](docs/foundation/unified-mediated-application-services.md).

Before treating a repository-wide change set as complete, run the maintained
quality gates:

```text
python -m ruff check src tests agent_rocko
python -m pytest
```

## Shared ingress checkpoint status

`SharedIngressGateway` persists atomic schema-version-2
`SharedIngressCheckpoint` records and continues to read version 1. Version 2
keeps current authority reservations separate from durable generation floors,
so expired or released reservations cannot permit generation reuse. Restart
recovery removes expired reservations, demotes restored backends until fresh
`ReadyEvidence`, and rejects malformed or oversized checkpoints fail-closed.

## Exact-instance TTS artifact metadata reads

The foundation can read metadata for one previously produced TTS artifact only
after shared ingress resolves the caller's exact build, instance, and
capability to a ready backend. The read uses the documented artifact metadata
route and returns an immutable artifact reference and metadata; it never
returns, transfers, or synthesizes audio bytes. Missing, ambiguous, expired,
or invalid routes issue no backend read, while transport and response failures
remain typed adapter outcomes.

## Immutable exact-instance TTS job lifecycle handle

The foundation owns an immutable `TtsJobLifecycleHandle` that pins one exact
TTS job instance. The handle carries `build_id`, `instance_id`, `capability_id`,
`model`, `job_id`, and the exact `registration` resolved at submission time.
Exact synthesis submission already exists and returns this handle only for the
resolved instance; exact job-status reads and lifecycle-bound cancellation
already exist for that handle. It is frozen (immutable) so the identity cannot
be altered once created. Status advancement and cancellation each re-resolve
that pinned registration through shared ingress; cancellation forwards the raw
`job_id` to the existing exact-instance cancellation adapter and makes exactly
one explicit transport call. A route or registration mismatch makes no
cancellation call, so there is no model-wide fallback. This one-explicit-call
boundary keeps sibling instances isolated and excludes polling, retries,
persistence, service/UI work, streaming, publication, and broader workflow
orchestration.

The lifecycle handle also has a completed, versioned checkpoint codec. Schema
version 1 emits deterministic compact UTF-8 JSON containing exactly
`schema_version`, `build_id`, `instance_id`, `capability_id`, `model`, `job_id`,
and the resolved `registration`. Decoding is strict: malformed JSON, duplicate
keys, missing or unknown fields, unsupported versions, invalid values, and
registration identity mismatches are rejected. The preserved identity is the
exact build, instance, capability, model, job, and resolved registration—not a
model-wide or sibling-replica reference.

## Durable exact-instance TTS lifecycle checkpoints

`TtsJobLifecycleCheckpointStore(path, max_size=...)` is the completed durable
checkpoint boundary for one immutable lifecycle handle. `save(handle, ...)`
persists the handle and, when supplied, bounded artifact intent
(`artifact_id` and positive `max_bytes`); `load()` retains the handle-only API,
while `load_checkpoint()` returns the complete persisted checkpoint. `restore(
gateway, now=...)`—also available as `load_revalidated`—loads the checkpoint
and returns the handle only after revalidating it against shared ingress.

Storage is bounded by `max_size` and is atomic: a validated payload is written
and synced to a same-directory temporary file, atomically replaced into place,
then the directory is synced. If the final directory sync fails, the store
attempts to restore the prior complete checkpoint before surfacing the failure.
Reads accept only bounded regular files and strict checkpoint data.

Restore first parses and validates the stored bytes, then resolves exactly the
handle's pinned `build_id`, `instance_id`, and `capability_id` at `now`. The
ready live registration must equal the immutable registration in the handle;
replacement, missing, ambiguous, expired, invalid, or not-ready routes are
rejected. Malformed, unknown, unreadable, or oversized checkpoint data is
rejected before consulting shared ingress. Every such failure is fail-closed:
no handle is restored and restore makes no TTS transport call. This boundary
persists validated identity and optional artifact intent only; it adds no UI,
service launch, automatic continuation, or job authority.

## Exact-instance TTS artifact-byte retrieval

`get_tts_artifact_bytes_through_ingress` retrieves one already-produced
artifact only after shared ingress resolves the exact ready TTS registration
from `build_id`, `instance_id`, and `capability_id`. Callers provide the
artifact identifier and a positive `max_bytes` limit. The returned
`TtsArtifactBytesResult` preserves the exact `bytes` payload together with
its media type and optional content length; it does not decode bytes as text.

Missing, ambiguous, expired, or invalid ingress routes return the deterministic
`TtsIngressRoutingError` family and perform no backend request. All other
transport, HTTP, malformed-response, and byte-limit failures remain typed
`TtsArtifactBytesError` outcomes. This bounded retrieval slice explicitly
excludes initiating synthesis, streaming/SSE, service launch, persistence,
ZIP/chunk transfer, and UI behavior.

## Bounded served UI projection

The first served UI projection is a loopback HTTP adapter over the production
`ConnectionSnapshot` contract. It can start from a live
`RepositoryVerticalSliceOperation`, a frozen slice, a snapshot, or a
reconstructed repository checkpoint. Ordered `ConnectionEvent` values advance
only the UI's immutable local projection; reads and client updates never mutate
the repository checkpoint or create a second workflow authority. Invalid,
duplicate, stale, cross-generation, gapped, malformed, and oversized updates
fail closed. Restart tests use the real repository checkpoint and connection
types rather than a mutable test double.

## Foundation architecture decisions

## Comprehensive structured operation logging

`OperationDebugLog` owns the first tell-all, bounded AR operation record at
`/var/log/agent-rocko/operations.jsonl`. Events use the strict product schema
in `contracts/product/operation-debug-event.schema.json`, correlate work across
stable identities, capture lifecycle timing/results/failures and bounded stack
traces, redact secrets and protected content, hash binary payloads, rotate into
compressed archives, and remain queryable after restart.

MiniMax Music 3 load, generation, and unload are the first real production
integration. Other operations remain explicitly unqualified until their
execution, failure, cancellation, and cleanup paths emit the same evidence.
This is backend foundation only; no new UI was started.

## Opt-in component catalog and installed-state authority

`config/product/optional-components.json` is the strict backend inventory for
heavy capabilities that must not silently enter the lean base distro. It covers
vLLM, all four llama.cpp choices, Codex CLI, Grok CLI, Omni/ComfyUI feature
packs, TTS core, and the 20 TTS donor engine choices. Every component is off by
default and targets the one direct AR-owned CPython 3.14.7 environment, a shared
native boundary, or an app-local native executable; no venv is created.

`OptionalComponentPlanner` expands dependencies, deduplicates compatible
shared dependency groups, reports known and unknown download/install/build
costs, exposes installed-target updates, blocks unqualified targets, and
requires explicit confirmation for expensive work. It is deliberately
side-effect free and reports `executes_commands: false`.

`OptionalComponentStateAuthority` persists exact installed versions and refs
under `/var/lib/agent-rocko/components` using bounded JSON, atomic replacement,
cross-process locking, revision CAS, and catalog fingerprints. Planning and
state changes emit structured operation-log evidence. The current lean build
keeps vLLM, llama.cpp variants, native CLIs, TTS engines, Omni, and ComfyUI out
of the default base graph. See ADR 0014.

`ComponentTransactionExecutor` owns the no-UI installation boundary. A
reviewed plan carries a deterministic SHA-256 digest and is replanned against
the current catalog and state revision before any mutation. Explicit drivers
stage and verify all work, commit and reverify it, then publish all exact
installed targets through one atomic state revision. Bounded transaction
journals support reverse rollback and restart recovery: interruptions before
state commit roll back, while interruptions after state commit finish cleanup.

The initial `ManagedTreeInstallDriver` qualifies AR-owned file-tree mechanics
with file/byte bounds, per-file hashes, symlink refusal, canonical receipt paths,
atomic rename/backups, and restoration. H6 adds the first production native
archive path: exact Codex CLI 0.150.1 artifact/payload/probe locking, member-by-
member safe extraction, H2-governed no-shell binary proof, and transactional
rollback. Product composition now adds bounded exact HTTPS acquisition and a
strict saved review bundle. `NativeComponentReleaser` shares the same component
execution lock and adds read-only exact release plans, explicit confirmation,
tree verification, atomic staging, state revision CAS, rollback, and restart
completion under H2. Neither path has a generic shell driver, and unqualified
catalog entries remain impossible to execute. See ADR 0015, ADR 0022, and ADR
0023.

## H6 ecosystem and installed-product backend

Agent Skills-compatible packages can be imported into immutable content-
addressed storage and published only after H5 qualification plus independent
review. MCP and ACP v1 are transport-neutral projections over the H3 headless
API and canonical model runtime; they open no listener and own no second
conversation store or scheduler. Remote-node pairing, signed attestation,
capacity/role/data checks, H2 admission, double fencing, signed completion, and
disconnect cleanup are explicit backend authorities rather than a claim of a
finished federation transport.

Backend product operations are available as:

```text
agent-rocko product doctor --mode source --format text
agent-rocko product updates [component-id ...] [--confirm-expensive]
agent-rocko product diagnostics --output /absolute/path/agent-rocko-diagnostics.zip
agent-rocko product component plan cli.codex
agent-rocko product component install cli.codex --plan /absolute/path/install-plan.json --operation-id OPERATION --confirm
agent-rocko product component release-plan cli.codex
agent-rocko product component release cli.codex --plan /absolute/path/release-plan.json --operation-id OPERATION --confirm
```

Doctor is read-only, update projection executes no command, and diagnostic
bundles are bounded, deterministic, manifested, and credential-redacted. The
Linux base setup now consumes `qualified-core-cp314.lock` instead of eagerly
installing historical optional graphs. Native acquisition/install and exact
release run under H2 with explicit confirmation, comprehensive logs, revision
CAS, atomic staging, rollback, and restart recovery. Live authenticated
protocol transport, whole-product self-replacement, donor breadth, and visual
UI remain separate unfinished gates. See ADR 0022, ADR 0023, and
`docs/reports/harness/2026-08-28-AR-H6-ECOSYSTEM-PRODUCT-REPORT.md`.

## Canonical mediated tools and durable provider turns

AR now projects one sealed role-visible tool catalog to OpenAI-compatible and
native Codex/Grok provider adapters. Tool requests are provider-neutral data,
not authority. Dispatch revalidates the exact H1 routing receipt and selected
skill, active H2 lease/owner/expiry/fencing receipt, active H3
operation/workload/attempt, closed argument schema, catalog version, and exact
approval when an effect requires one.

The built-in repository surface now includes bounded read-only
`repository.file_hash`, `repository.local_ref_audit`, `repository.manifest`,
`repository.read_range`, and `repository.search` plus the explicitly injected
`repository.self_build_status` and `repository.prepare_candidate_file` tools.
Read/search reject traversal,
links/reparse points, unstable identities, and excessive files, entries,
lines, bytes, or results. Manifest output is content-free and skips hidden,
dependency, VCS, venv, and cache trees by default. Candidate preparation
accepts one exact bounded add,
replace, or delete action, requires exact durable approval, and delegates to
H4's existing content-addressed workspace assembler. It never edits or
promotes running source.

`repository.search` version 1.1 keeps literal matching as the default and adds
TQ's restricted `safe_regex_v1` option. That option permits fixed-width
literals, dots, character classes, and boundary anchors only; quantifiers,
groups, lookarounds, alternation, escape aliases, malformed classes, and
unknown modes fail before traversal. Regex lines are capped at 64 KiB with a
nine-second cooperative deadline, and every line checks cancellation.

`repository.local_ref_audit` directly adapts TQ's bounded site-reference audit
inside the same read-only authority. It scans only declared HTML/HTM, CSS, and
JS/MJS/CJS syntax, reports its deliberately incomplete language scope, strips
query/fragment data, and never returns contents or absolute paths. Entity and
percent decoding precede containment. Windows ADS/device ambiguity, traversal,
links/reparse points, unstable targets, excess files/bytes/references/tokens,
and results over 60 KiB fail closed or truncate with explicit truth.

Tool execution persists prepared and terminal hash-chain events and immutable
result artifacts. Completed calls replay their receipt without rerunning; an
uncertain prepared effect becomes indeterminate. Provider turns are likewise
bounded, durably observed, resumable after approval, and capped at eight turns
and 64 tool calls by default. One operation-composition factory supplies the
registry, executor, provider runner, and headless approval control without a
second broker, lifecycle, global, or port.

CPU-only live `codex-cli 0.150.1` qualifications now cover file hashing,
repository search/range reading, and exact-approval self-build candidate
preparation. The self-build run completed four provider turns and three tool
calls, sealed and reloaded one H4 candidate, left running source unchanged,
and reached zero active leases, processes, activities, cleanup requirements,
and contained children. It did not qualify or promote the model-created
candidate; those remain separate guardian phases. No run used a local model,
GPU, venv, second Python, product listener, or UI.

Fresh wheel and relocated portable evidence is recorded in
`docs/qualification/2026-08-28-mediated-self-build-portable-release.json`. The
promoted rootfs is generation `AgentRocko-0.1.0-20260828-092152`,
1,241,180,160 bytes, SHA-256
`A23556EC463B478A2016974A1152809FC5CD057E01DFD0A607525F629BC53518`.
See ADR 0024 and `docs/reports/harness/2026-08-28-AR-MEDIATED-TOOLS-AND-CODEX-LIVE-REPORT.md`.

## Typed shared-ingress TTS restart composition

`SharedIngressTtsRestartRequest` is the frozen request for one durable TTS
restart/fresh-dispatch choice. `dispatch_tts_restart_through_ingress` accepts
the existing `SharedIngressGateway` and injected transports/dependencies, checks
the exact request type plus positive byte/checkpoint bounds and paired durable
artifact/receipt paths, then delegates to `dispatch_tts_restart` exactly once.
It forwards every accepted value unchanged and adds no authority, routing,
polling, retry, retrieval, recovery, delivery, retirement, or transport work.

## Public TTS operation bridge contract

The public operation bridge is `TtsOperationBridgeCommand` with its
`TtsOperationBridgeResult`, dispatched by `dispatch_tts_restart_operation`
(also exported as `bridge_tts_operation`). It composes the existing
`SharedIngressTtsRestartRequest` with durable operation authority and
generation-aware connection authority: those authorities validate and accept
or reject the event before restart dispatch.

An accepted command performs exactly one dispatch. Validation or rejection
(including illegal operation and stale or duplicate generation) performs zero
transport calls and preserves the prior authoritative state. Durable
command/result mappings support restart reconstruction from persisted request
and authority projections without re-running transport, and generation-aware
connection authority keeps stale-generation events from changing the live
projection.

This bridge is transport-neutral and explicitly excludes UI, service launch,
retry, routing, transport, and artifact-delivery authority. The root-importable
`execute_tts_operation_bridge` guard and `TtsOperationBridgeOutcome` own the
single-caller checkpoint boundary:
it records the exact command before dispatch, records the exact result after one
bridge call, restores completed results without replay, and treats a persisted
command as an indeterminate recovery barrier.

- [ADR 0001: Runtime isolation and typed adapters](docs/decisions/0001-runtime-isolation-and-typed-adapters.md)
- [ADR 0002: Generation-aware client connection and projection authority](docs/decisions/0002-generation-aware-client-connection.md)
- [ADR 0003: Typed bounded control workspace](docs/decisions/0003-typed-bounded-control-workspace.md)
- [ADR 0004: Retained-agent handles and bounded mailboxes](docs/decisions/0004-retained-agent-handles-and-mailboxes.md)
- [ADR 0005: Candidate-based self-improvement qualification](docs/decisions/0005-candidate-self-improvement-qualification.md)
- [ADR 0006: Restartable repository-work vertical slice](docs/decisions/0006-restartable-repository-vertical-slice.md)
- [ADR 0007: Local-first stable shared ingress and discovery](docs/decisions/0007-local-first-shared-ingress.md)
- [ADR 0008: Exact-instance TTS adapters through shared ingress](docs/decisions/0008-exact-instance-tts-adapters-through-shared-ingress.md)
- [Decision 0009: Durable TTS operation-bridge checkpoints](docs/decisions/0009-durable-tts-operation-bridge-checkpoints.md)
- [ADR 0010: Agent Rocko product identity, Linux distro, and stable ingress](docs/decisions/0010-agent-rocko-product-identity-linux-distro-and-ingress.md)
- [ADR 0011: Omni placement families and stable GPU identity](docs/decisions/0011-omni-placement-families-and-stable-gpu-identity.md)
- [ADR 0012: AR-owned VME project persistence](docs/decisions/0012-ar-owned-vme-project-persistence.md)
- [ADR 0013: Bounded comprehensive operation and debug logging](docs/decisions/0013-bounded-comprehensive-operation-debug-log.md)
- [ADR 0014: Opt-in component catalog, planning, and installed state](docs/decisions/0014-opt-in-component-catalog-planning-and-state.md)
- [ADR 0015: Transactional component execution and recovery](docs/decisions/0015-transactional-component-execution-and-recovery.md)
- [ADR 0016: Canonical model harness and first read-only durable operation](docs/decisions/0016-canonical-model-harness-and-read-only-operation.md)
- [ADR 0017: Canonical system, role, skill, and native-CLI routing](docs/decisions/0017-canonical-system-role-skill-and-native-cli-routing.md)
- [ADR 0018: Global resource broker and ready-frontier scheduling](docs/decisions/0018-global-resource-broker-and-ready-frontier-scheduling.md)
- [ADR 0019: Durable recursive agents, context, knowledge, and headless control](docs/decisions/0019-durable-recursive-agents-context-knowledge-and-headless-control.md)
- [ADR 0020: Transactional self-building and Linux containment](docs/decisions/0020-transactional-self-building-and-linux-containment.md)
- [ADR 0021: Benchmarked learning and policy promotion](docs/decisions/0021-benchmarked-learning-and-policy-promotion.md)
- [ADR 0022: Qualified ecosystem projections, remote trust, and product operations](docs/decisions/0022-qualified-ecosystem-projections-remote-trust-and-product-operations.md)
- [ADR 0023: H2-owned native component lifecycle and lean portable qualification](docs/decisions/0023-h2-owned-native-component-lifecycle-and-lean-portable-qualification.md)
- [ADR 0024: Canonical mediated tools and durable provider turns](docs/decisions/0024-canonical-mediated-tools-and-durable-provider-turns.md)
- [ADR 0025: Native Windows guardian and installed-product replacement](docs/decisions/0025-native-windows-guardian-and-installed-product-replacement.md)
- [ADR 0026: Reviewed candidate command and test tools](docs/decisions/0026-reviewed-candidate-command-and-test-tools.md)
- [ADR 0027: Bounded recursive supervision and crash-safe schedule dispatch](docs/decisions/0027-bounded-recursive-supervision-and-crash-safe-schedule-dispatch.md)

## Superseding multi-file self-build-plan checkpoint

AR now exposes `repository.prepare_candidate_plan` only when an explicit,
reviewed qualification-template catalog is injected. One exact approval may
authorize at most eight add/replace/delete changes, 32 KiB of aggregate
content, and sixteen bounded check specifications. The provider may choose
reviewed check IDs and their acyclic dependencies; it cannot choose an
executable, argument vector, resource envelope, evaluator, reviewer, guardian,
or promotion action. An independent compiler revalidates every candidate and
plan identity, then maps the selected IDs to host-owned exact H2 workloads.
No generic shell or provider promotion authority exists.

A live CPU-only `codex-cli 0.150.1` run prepared a two-file candidate, passed
two independently compiled qualification checks, received independent review,
completed a three-check guardian promotion, resumed the originating objective,
and stopped its runtime with zero resource or containment residue. The run
used four provider turns and three mediated calls; the provider had no
qualification, review, or guardian authority. Evidence is in
`docs/qualification/2026-08-28-mediated-self-build-plan-codex-cli.json`.

Fresh generation `AgentRocko-0.1.0-20260828-104735` contains one direct
AR-owned CPython 3.14.7, no venv, no build toolchain, and no donor runtime
dependency. Its independently relocated 1,241,384,960-byte rootfs, SHA-256
`4B3E25E311A314F976BD586308EE875C3142B5854CC2CB7E578A944CC5CC5890`,
is promoted at `linux/rootfs.tar.gz`; all six visible envelope files match the
retained generation. The first direct relocation check correctly failed
because first-start resource configuration had not run. After the normal
non-UI initializer created that configuration, the same artifact passed.
Both records and the release facts are preserved in
`docs/qualification/2026-08-28-mediated-self-build-plan-portable-release.json`.

## Superseding native guardian and installed replacement checkpoint

The previously open installed whole-product replacement and compiled Windows
guardian/safe-mode boundaries are now implemented and qualified. Root
`AgentRocko.exe` is the 370,688-byte, Rust-standard-library-only guardian;
`AgentRockoRuntime.exe` is the replaceable host. The guardian owns one named
mutex, exact hashes, the six-file switch journal, handoff acknowledgement,
loopback build identity, exact child monitoring, whole-distro stop, rollback,
bounded restart, safe mode, and tell-all native events. It owns no model,
agent, scheduler, shell, installer, or UI logic.

Fresh generation `AgentRocko-0.1.0-20260828-124856` is promoted. Its rootfs is
1,241,681,920 bytes, SHA-256
`47B4A4ECF86B26EE6304893AAF1729295B56C2EA1467E3B78E801226241E6CF4`.
Independent relocation proved direct CPython 3.14.7, no venv/user site/build
toolchain, all required modules/data, clean H2 resources, and a passing doctor.
A separate no-runtime qualifier switched the exact real 1.24 GB envelope from
the prior generation to this build and explicitly restored the prior bytes.
The final visible guardian status reports the new build active, safe mode off,
and no pending/recovery state. The former visible launcher/envelope remains at
`build/portable/visible-envelope-pre-native-guardian-20260828-135401`.

Final gates are Ruff clean, 1,502 passed and 6 expected skips, four Rust tests,
Rust formatting, and Clippy with warnings denied. Current honest estimates are
TQ transfer **95%**, competitive behavior built **77%**, neutrally proven
superiority **0%**, complete planned harness **87% (8.7/10)**, H4 **98%**, and
H6/backend **88%**. This is not 10/10: stable-guardian self-update requires a
separate qualified bootstrap, and command/browser/creator breadth, recursive
and semantic evidence, neutral benchmarks, donor integration, and unified UI
remain. Read ADR 0025 and
`docs/qualification/2026-08-28-native-guardian-portable-release.json`. Tell
the user before visual UI work.

## Superseding reviewed candidate command/test checkpoint

AR now exposes a closed candidate-only command/test catalog under the existing
H1 routing, H2 resource, H3 durable-operation, and H4 isolated-self-build
authorities. A model selects only an exact candidate/build/check identity. It
cannot provide shell text, executable, argv, cwd, timeout, environment,
resources, evaluator, reviewer, guardian, or promotion behavior. Nested native
execution borrows the already admitted H2 lease without double reservation or
premature release and retains exact process identity, no-shell execution,
bounded logs, cancellation/timeout termination, and confirmed cleanup.

Corrected portable generation `AgentRocko-0.1.0-20260828-153013` has a
1,241,784,320-byte rootfs with SHA-256
`1EEB680D75B6DDD049D57F9E2803B7F74E2E6768B6EA048399E07B875798A94B`.
It contains direct AR-owned CPython 3.14.7, no venv/user site/build toolchain,
and no donor runtime dependency. Its PGO run passed 43/43 files and 9,910 tests
with 273 skipped; 114 modules had zero missing or failed imports; 93 build
packages were purged.

Independent installed qualification passed completed/non-zero/timeout/cancel,
exact approval and routing, replay, bad-build rejection, crash ambiguity,
immutable source/candidate checks, and zero active H2 residue. Its 68-line
operation log is 71,071 bytes with SHA-256
`CD8932F6F97E9E37A66A456FB331A8FFF3C32300492561556FFB9658C58F19D0`.
The final focused gate passed 62 tests in 13.56 seconds; `src`, `tests`, and
`packaging` are Ruff-clean. A whole-repository audit separately records 43
existing E402 findings in the donor-derived TTS server/worker files.

Current honest estimates are TQ transfer **96%**, competitive behavior built
**80%**, neutrally proven superiority **0%**, complete planned harness **89%
(8.9/10)**, H4 **99%**, and H6/backend **89%**, with a five-point uncertainty
band. Stable-guardian bootstrap update, closed browser/web/computer/creator/
publication backends, broader recursive/semantic proof, neutral benchmarks,
donor product integration, and unified UI still prevent 10/10. Read ADR 0026
and
`docs/qualification/2026-08-28-reviewed-candidate-commands-portable-release.json`.
Tell the user before visual UI work.

## Superseding recursive supervisor and schedule checkpoint

AR now drives exact dependency-ready durable operation graphs through the one
existing H2 scheduler and broker. Independent ready workloads run concurrently
under explicit worker/pass/admission bounds. `running` is persisted before an
effect, exact declared acceptance is mandatory, dependency failures propagate,
and exact H2 leases are released only after process/activity cleanup. Ambiguous
running effects are never replayed; complete persisted verification may resume
without repeating the executor.

Schedule advance and the prepared effect barrier are one atomic canonical
command. A per-occurrence cross-process lease prevents a live handler from
being mistaken for a crashed one. Prepared occurrences without terminal
receipts become indeterminate and are not rerun; missing handlers leave their
schedules due and unchanged. This adds no queue, scheduler, Python, venv, port,
or UI.

The focused gate passed 106 tests with two expected skips. The complete source
gate passed 1,556 tests, six expected skips, and 399 subtests. Fresh isolated
no-venv wheel
`build/wheel-h3-supervisor-20260828-175646/agent_rocko-0.1.0-py3-none-any.whl`
is 812,012 bytes with SHA-256
`8FBC11392C41FF780698D3B887489572A4C607779177129D24ABF96E9F93AC64`.
Current honest estimates are TQ transfer **97%**, competitive behavior built
**82%**, neutrally proven superiority **0%**, and the complete planned harness
**90% (9.0/10)**. Read ADR 0027 and
`docs/qualification/2026-08-28-h3-recursive-supervisor-schedule-dispatch.json`.
The newest source is not yet installed in the latest qualified rootfs.

## Frontend-neutral application-service checkpoint

At this checkpoint AR had one strict packaged catalog of 29 versioned capabilities covering
the harness, models, TTS, Omni, ComfyUI, VME, artifacts, operations,
components, resources, logs, observability, settings, health, and shutdown.
`ApplicationServiceRegistry` gives trusted callers and future HTTP, WebSocket,
CLI, MCP, ACP, automation, and GUI adapters the same typed authorization,
availability, cancellation, deadline, size, result, error, and payload-free
audit boundary.

Static contracts do not claim runtime availability. Explicit bindings project
dynamic status from the existing lifecycle/resource/component authorities;
missing, invalid, mismatched, or stale status fails closed. Discovery describes
installable capabilities separately from whether the caller is authorized to
invoke them. No private listener address or user content enters the catalog.

The complete source suite passed 1,571 tests with six expected skips. The
isolated no-venv wheel is 825,659 bytes with SHA-256
`6D1D3BFE2CF13949B6E216C3F8003C8BCD62B1E20D366C146EEDC56B50374616`.
Read ADR 0028 and
`docs/qualification/2026-08-28-application-services.json`. Authenticated public
transport is the next pre-UI area; no visual UI has begun. The newest source is
not installed in the latest qualified portable rootfs.

## Authenticated single-listener remote-ingress checkpoint

The existing AR listener now publishes native `/api/v1/...` application
services with durable scoped/revocable client credentials, request replay and
identity-conflict fencing, request/byte/concurrency limits, deadlines, bounded
JSON, and content-free audit attribution. The CLI issues the high-entropy token
once and persists only its digest. Direct non-loopback publication requires TLS;
an authenticated trusted reverse proxy may terminate TLS while AR remains on
loopback.

Streaming service handlers emit contiguous bounded events as flushed SSE with
socket backpressure, cancellation on disconnect, and terminal outcome. HTTPS +
SSE is the stable base; AR does not contain precarious hand-written WebSocket
framing. The old local compatibility projection is not publicly exposed.

Core health and exact-confirmation whole-product shutdown are real shared
service bindings. Shutdown runs the existing distro cleanup authority and then
closes the same listener. The focused gate passed 103 tests; the broad gate
passed 1,599 with six expected skips before one final source-unchanged TLS-wrap
test was added. The isolated no-venv wheel is 849,395 bytes with SHA-256
`9D868BF751AAFC6C142C359900C606D8DF9AB1070C82B61C934FAC3C82970425`.
Read ADR 0029,
`docs/foundation/remote-ingress-operations.md`, and
`docs/qualification/2026-08-28-remote-ingress.json`.

Real OpenAI/donor compatibility adapters remain coupled to their forthcoming
model/creator bindings rather than making false route-name claims. No visual UI
work has begun, and the newest source is not installed in the latest qualified
portable rootfs.

## Headless ComfyUI control-plane checkpoint

The first Area 5 creator slice is now integrated through the existing typed
application services, authenticated port 10190 ingress, normalized operations,
durable job documents, content-addressed artifacts, H1 private workers, H2
resources, exact containment and whole-product shutdown. It supports bounded
API-graph analysis, live node/model/system discovery, durable idempotent
submission, queue/history/job progress, events, exact-safe cancellation,
streamed image/audio/video/animation artifact import, dry-run-first lifecycle,
and exact restart adoption. No donor public proxy or private address is exposed.

The private supervisor launches an installed ComfyUI directly with the active
AR Python, refuses venv execution, uses managed loopback ports and AR-owned
data/cache/log roots, and requires H2 before any GPU start. Ambiguous submission
responses become durable `indeterminate` and are never automatically replayed.

Completed PNG batches are fully staged before CAS publication. The exact
streamed IHDR is validated, every staged chunk is walked and hash-read under a
4,096-chunk ceiling, a parsed zero-length IEND must end the file, and the same
bytes must match the stream's exact size/SHA-256 receipt. Bounded Comfy
`prompt`/`workflow` text chunks contribute canonical JSON identity facts only;
depth/item limits are enforced before object allocation and raw JSON is not
separately copied into metadata, receipts, or logs. Definite failures roll back
only newly created state; ambiguous save outcomes retain possible committed
output, and interrupted H2 cleanup is deterministically retried and persisted
by terminal reconciliation.

The source gate passed 1,652 tests, six expected skips, and 399 subtests. Ruff,
compilation, 122 JSON documents, diff check, 92 focused tests, and an isolated
no-venv wheel passed. The wheel is
`build/wheel-headless-comfy-20260828-214519/wheel/agent_rocko-0.1.0-py3-none-any.whl`,
931,637 bytes, SHA-256
`6513E383585F64105064E276FC987CCDC6D7BC9ED7BAA373FBE0BFAD730AE1C8`.

This is qualified with explicit limits: ComfyUI/source/models were not
installed by this slice, no GPU/model or perceptual test ran, raw artifact bytes
are not yet claimed over the remote data plane, and broader Omni placement and
workers remain. Read ADR 0032 and
`docs/foundation/headless-comfyui-workflows.md`. No visual UI work has begun,
and this wheel is not claimed installed in the retained portable rootfs.

## Omni catalog, placement, and CPU media checkpoint

The current catalog has 30 capabilities after adding `media.finish`. The next
Area 5 source slice preserves Omni's actual engine differences before
porting more workers. A strict twelve-family catalog records current variants,
optional packs, dependency policy, transfer/confidence state, modalities,
operation modes, and distinct placement mechanisms. `omni.manage` performs
trusted weight-free placement analysis without letting a remote caller invent
GPU state. Catalog presence is not reported as installed inference.

AR also now owns one shared CPU-first `media.finish` runtime; `vme.render`
binds to the same implementation. It accepts immutable artifact IDs and typed
transform values only, runs FFprobe/FFmpeg without a shell under H2 and exact
containment, persists stage progress and explicit recovery, supports exact
cancellation, validates outputs, and publishes both finished media and a
readable processing manifest to the shared CAS. Real WAV and MP4 CPU fixtures
pass with zero active leases afterward.

This remains qualified with limits until the final source/wheel gate recorded
for ADRs 0033 and 0034. Audio Lab/ACE-Step and remaining Omni adapters,
multi-segment/two-pass/stabilization work, perceptual review, raw remote artifact
bytes, full VME timeline rendering, and portable-rootfs installation remain.
No model, GPU, second Python, venv, public port, or visual UI was added.

## Typed TTS application-service checkpoint

`tts.manage`, `tts.synthesize`, and `tts.transcribe` are now real bindings on
the frontend-neutral service registry and authenticated `/api/v1` ingress.
They use an explicit loopback-only private client, never a caller-selected
donor route. The service preserves the gateway's engine-specific schema,
durably fences submission and chunk/SRT commands, requires consent for voice
artifact import, streams reference/transcription audio without base64 bloat,
and imports audio, captions, timing, and transcript results into the common
artifact store. Returned documents redact private paths, ports, tokens, and
private URLs.

The complete TTS-named source regression gate passes 404 tests, one expected
skip, and 46 subtests. No model or GPU was loaded. Individual optional model
packs remain separately qualified, and this source is not yet claimed in the
portable rootfs. Read ADR 0035 and
`docs/foundation/headless-tts-application-services.md`. No visual UI work has
begun.

## Typed VME project and timeline checkpoint

`vme.projects` and `vme.timeline` are now real authenticated application
services. Projects use a bounded media bin whose stable media IDs point to
verified immutable common artifacts; non-text clips never carry caller paths.
Preview verifies the exact revision and artifacts without writing. Apply adds
a durable command/idempotency fence, optimistic conflict handling, affected
entity IDs, inverse descriptions, deterministic artifact retention, and
ordered generation/cursor events. Named project create/delete are also durable
and replay-safe.

The focused headless tests cover these core semantics. Advanced donor effects,
animation/composition and exact timeline-to-FFmpeg parity remain separately
qualified work; `vme.render` continues to share the common finished-media
runtime. The separate VME Windows build and donor 159-route bridge remain
excluded. Read ADR 0036 and
`docs/foundation/headless-vme-project-and-timeline.md`. No GPU/model, second
Python, venv, public port, or visual UI was added.

## Content-free observability and resource checkpoint

`observability.read` and `resources.read` are now real authenticated
application services on the one ingress. AR owns one bounded durable event
store with exact source/event replay fences, generation/cursor history,
correlation indexes, source watermarks, collector health/freshness/completeness,
content-free dimensions, distinct measure status/semantics, and bounded
p50/p95/p99 distributions. Unknown values remain null rather than becoming
zero.

Application-service lifecycle events and optional harness model metrics feed
the authority without prompts, completions, messages, tool values, secrets,
paths, or artifact contents. Codex/Grok CLI token observations remain
cumulative; request-shaped provider observations remain delta. Host counters
and H2 state are available through the read-only resource projection. Missing
context/memory, training, governance/incident/update, and evaluation/regression
adapters report `unavailable` instead of serving the isolated dashboard
fixtures as live data.

Read ADR 0037 and
`docs/foundation/content-free-observability-and-resources.md`. No dashboard UI,
public port, Python, venv, model, or GPU workload was added.

## Lean optional-component checkpoint

`components.read` and `components.manage` now expose the optional-component
catalog, lean first-run choices, durable installed state, dependency-deduplicated
plans, expensive-work confirmation, update visibility, and the separately
qualified native lifecycle through the one application-service registry. An
unselected component downloads and starts nothing, and pending targets remain
visible but cannot execute.

The first-run result has a strict public schema and reports size, time, cost,
licensing, and hardware facts as exact values or honest unknowns. The normal
runtime remains one direct CPython 3.14.7 with no venv. Shared dependency groups
are installed once only when exact compatibility matches. A compatibility
exception requires reproduced conflict evidence and an independently removable
named pack.

The current native Codex path is exact-version/size/hash locked, staged,
verified, atomically published, recoverable, and app-local. Other Python,
source-build, model, content, repair, disable, resumable-transfer, SBOM/license,
and shared-blob removal drivers remain explicit per-pack qualification gates.
Read ADR 0038 and `docs/foundation/lean-optional-components.md`.

## Generated native API and reference-client checkpoint

The OpenAPI 3.1 document and SHA-256 schema manifest are generated from the
same strict application-service catalog used by direct invocation and the
authenticated `/api/v1` ingress. `contracts.read` returns the manifest,
OpenAPI, bounded examples, and allowlisted product schemas through port 10190.
Live capability discovery—not a static document—remains readiness truth.

`agent-rocko-client` is a standard-library external client/CLI for discovery,
generic native invocation, SSE and terminal receipts, generation/cursor replay,
final operation snapshots, capability-native cancellation, contracts, and
resumable artifact downloads. It rejects plain HTTP off loopback and does not
print its bearer token.

Remote artifact transfer now reads bounded verified ranges from the common CAS
and publishes a resumed destination only after full SHA-256 verification. The
current base64 JSON projection is correct but has declared transport overhead;
a later binary projection can optimize it without changing authorities or
semantics. Read ADR 0039 and
`docs/foundation/native-api-and-reference-client.md`.
